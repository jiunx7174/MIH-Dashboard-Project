"""A table of the FastAPI in one parquet file (Override, Section Params).

Every change reads the whole file and writes it again. Without a lock, two changes at
the same time lost one of them, and somebody reading in between found half a file. When
the program was killed while writing, the table of every well was gone.

Now one request at a time uses the file, and a change is first written to a second file
that then takes the place of the old one: the table is always the old or the new one.
Only the FastAPI (one process) uses these files, so a lock in memory is enough.
"""
import os
import shutil
import threading

import pandas as pd


class TableFile:
    def __init__(self, path, columns=None, defaults=None):
        """columns: start with an empty table if the file does not exist yet.
        defaults: {column: value} for a column that was added later. Rows without a value
        (stored before that, or sent by an app version without the column) get this value."""
        self.path, self.columns, self.defaults = path, columns, defaults or {}
        self._lock = threading.Lock()

    def _fill(self, df):
        df = df.copy()
        for column, value in self.defaults.items():
            if column in df:
                df[column] = df[column].astype(object).where(df[column].notna(), value)
            else:
                df[column] = pd.Series(value, index=df.index, dtype=object)
        return df

    def _read(self):
        if self.columns is not None and not os.path.exists(self.path):
            return self._fill(pd.DataFrame(columns=self.columns))
        return self._fill(pd.read_parquet(self.path))

    def _write(self, df):
        new = self.path + ".new"
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        with open(new, "wb") as f:
            df.to_parquet(f, index=False)
            f.flush()
            os.fsync(f.fileno())
        if os.path.exists(self.path):
            # it stays a file of the same user, who may want to copy or replace it
            shutil.copymode(self.path, new)
            if hasattr(os, "chown"):
                old = os.stat(self.path)
                try:
                    os.chown(new, old.st_uid, old.st_gid)
                except OSError:
                    pass
        os.replace(new, self.path)

    def read(self):
        with self._lock:
            return self._read()

    def change(self, delete=(), insert_df=None):
        """Delete and add rows in one write, so all of it is stored or nothing.

        delete: keys {column: value}; rows that have all values of a key are deleted.
        insert_df: rows to add, after the delete. A row that is stored already is not
        added again: the app sends a request again when the answer got lost, and that
        gave double rows. Returns how many rows were (deleted, added)."""
        with self._lock:
            df = self._read()
            found = pd.Series(False, index=df.index)
            for key in delete:
                match = pd.Series(True, index=df.index)
                for column, value in key.items():
                    match &= df[column] == value
                found |= match
            new = df[~found].reset_index(drop=True)
            n_kept = len(new)
            if insert_df is not None:
                new = pd.concat([new, self._fill(insert_df)], ignore_index=True)
                new = new[~(new.duplicated() & (new.index >= n_kept))]
            changed = int(found.sum()), len(new) - n_kept
            if any(changed):
                self._write(new)
            return changed
