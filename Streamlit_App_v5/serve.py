"""Starts the app on the server: streamlit run serve.py (see Dockerfile-v5).

The same app as "streamlit run Main.py", but the JavaScript and CSS files are sent compressed.
"""
import streamlit as st
from starlette.middleware import Middleware

from PDU_Func.StaticGzip import StaticGzip

app = st.App("Main.py", middleware=[Middleware(StaticGzip)])
