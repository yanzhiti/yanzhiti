# -*- coding: utf-8 -*-
import urllib.request
for url in ["http://127.0.0.1:8665/api/models", "http://127.0.0.1:8665/health"]:
    try:
        with urllib.request.urlopen(url, timeout=8) as r:
            print("BACKEND_OK", url, r.status)
    except Exception as e:
        print("BACKEND_FAIL", url, type(e).__name__, str(e)[:100])
