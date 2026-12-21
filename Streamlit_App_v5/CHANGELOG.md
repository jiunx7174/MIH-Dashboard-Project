# RTDC changelog

The number is `major.minor.patch`, and it is stored in `VERSION` in `pdu_ui.py`.

- **major**: a new generation of the app (v5 is the PDU design).
- **minor**: new functions or a changed page.
- **patch**: fixes only.

## 5.4.3 - December 2026
- Rig activity: the time can be changed with Update and is sent to DOME. Insert, Remove and Update are checked in DOME and recalculate the Activity Summary of the hours whose activity changed.

## 5.4.2 - December 2026
- The JavaScript and CSS files of the app are sent compressed: about 3 MB instead of 10 MB on a first visit. The server runs serve.py.

## 5.4.1 - December 2026
- The tabs beside the log stay in place when the page scrolls. The log is a little shorter.
- Rig activity shows all its columns: more room and smaller letters.

## 5.4.0 - December 2026
- Activity override is now part of Activity mapping: tabs Rig activity, Section params and Override beside the log, and tabs Activity summary, Realtime data and Override table below it.
- Ticked rows of the Activity summary mark only their own hours. Each gets its own override.
- The realtime log is twice as high and about 10% wider.
- Start, End and Apply range have their own row. Times copied from the tables can be pasted.
- Name and version of the app below the logo.

## 5.3.0 - December 2026
- Realtime log: up to 4 tracks with several logs each, optional Stand and Connection tracks, one straight hover line.
- Hide or show columns in the tables. Less data in memory and less to draw.

## 5.2.0 - December 2026
- Home lists the active wells. A click opens the well in Activity mapping.
- Dates count only after Apply range.

## 5.1.0 - December 2026
- The reason of an override is stored in the override table.

## 5.0.0 - December 2026
- The PDU design, on top of the safe saves of v4.
