"""Current Windows user protection. Never put secrets on a command line."""
import os, re, tempfile
from pathlib import Path
import win32crypt
STATE=Path.home()/"AppData/Local/GeminiDesk/Studio"
TOKEN=STATE/"ngrok.dpapi"
def save_token(token):
    value=token.strip()
    if not re.fullmatch("[a-zA-Z0-9_!.-]{25,280}",value): return False
    secret=win32crypt.CryptProtectData(value.encode('ascii'),"Gemini Desk | ngrok",None,None,None,1)
    STATE.mkdir(exist_ok=True,parents=True)
    with tempfile.NamedTemporaryFile(mode='wb',dir=STATE,delete=False) as f:
        f.write(secret)
    os.replace(f.name,TOKEN)
    return True
def load_token():
    return win32crypt.CryptUnprotectData(TOKEN.read_bytes(),None,None,None,1)[1].decode('ascii')

