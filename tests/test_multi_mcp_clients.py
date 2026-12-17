import base64
import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "app"), str(ROOT / "vendor")]

import mcp_clients
import panel
from files import Workspace
from host import DeskAuth, Gate, make_app
from starlette.testclient import TestClient

BASE = "https://desk.example.org"
GOOGLE = "https://oauth-redirect.googleusercontent.com/r/test"
CHATGPT = "https://chatgpt.com/connector/oauth/test_exact_id"
CLAUDE = mcp_clients.CLAUDE_CALLBACK
CUSTOM = "https://trusted-model.example.org/oauth/desk"


class MultiMcpClients(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=ROOT)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cfg = self.root / mcp_clients.CONFIG_NAME

    def authorize(self, http, auth, uri, *, registered=None):
        base = {"client_name": "test client", "redirect_uris": [uri],
                "token_endpoint_auth_method": "client_secret_post",
                "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"]}
        if not registered:
            registered = http.post("/register", json=base)
        self.assertEqual(registered.status_code, 201, registered.text)
        keys = registered.json()
        verifier = "PKCE-VERIFIER.1234-abcdefghijklmnopqrstuvwxyzabcdefgh"
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        auth_response = http.get("/authorize", params={"client_id":keys["client_id"], "response_type":"code",
            "code_challenge":challenge, "code_challenge_method":"S256", "redirect_uri":uri,
            "resource":BASE+"/mcp", "scope":"mcp", "state":"state-probe"}, follow_redirects=False)
        self.assertEqual(auth_response.status_code, 302, auth_response.text)
        page = urlsplit(auth_response.headers["location"]).path
        pending = http.get(page, params={"continue":"1"}, follow_redirects=False)
        self.assertEqual(pending.status_code, 200)
        self.assertNotIn("location", pending.headers)
        self.assertTrue(auth.approve(page.rsplit("/",1)[1]))
        decision = http.get(page, params={"continue":"1"}, follow_redirects=False)
        self.assertEqual(decision.status_code, 302)
        loc = urlsplit(decision.headers["location"])
        self.assertEqual(loc._replace(query="").geturl(), uri)
        q = parse_qs(loc.query)
        self.assertEqual(q["state"], ["state-probe"])
        data = {"grant_type":"authorization_code", "client_id":keys["client_id"],
            "client_secret":keys["client_secret"],"code":q["code"][0],"redirect_uri":uri,
            "resource":BASE+"/mcp"}
        wrong = http.post("/token",data={**data, "code_verifier":"wrong-proof-abcdefghijklmnopqrstuvwxyz123456789"})
        self.assertEqual(wrong.status_code,400)
        token = http.post("/token",data={**data, "code_verifier":verifier})
        self.assertEqual(token.status_code,200,token.text)
        self.assertEqual(http.post("/token",data={**data,"code_verifier":verifier}).status_code,400)
        return token.json()

    def test_defaults_and_configuration_reject_broad_entries(self):
        auth = DeskAuth(self.root/"auth.sqlite3", BASE, "fixture")
        self.assertTrue(auth.is_allowed_callback(GOOGLE))
        for uri in [CHATGPT, CLAUDE, CUSTOM]:
            self.assertFalse(auth.is_allowed_callback(uri))
        for uri in ["https://trusted.org/*", "https://trusted.org/a?x=1", "https://trusted.org/a#fragment",
                    "https://user@trusted.org/oauth/callback", "http://trusted.org/oauth/callback",
                    "https://127.0.0.1/oauth/callback","https://loopback.local/oauth/callback",
                    "https://trusted.org:443/oauth/callback","https://trusted.org/../callback",
                    "https://trusted.org/%2Fcallback","https://trusted.org/oauth\\callback"]:
            with self.subTest(uri=uri), self.assertRaises(ValueError):
                mcp_clients.validate_config({"claude":False,"chatgpt":"","custom":[uri]})
        self.cfg.write_text("!"*8200)
        self.assertEqual(mcp_clients.read_config(self.cfg),{"claude":False,"chatgpt":"","custom":[]})

    def test_native_panel_config_handling_and_runtime_load(self):
        service = SimpleNamespace(gate=object())
        obj = panel.Panel(service, prefs=self.root / "recent.json")
        with patch.object(panel,"STATE",self.root):
            self.assertEqual(obj.call("mcp_clients",{})["data"]["custom"],[])
            good={"claude":True,"chatgpt":CHATGPT,"custom":[CUSTOM,CUSTOM]}
            result=obj.call("mcp_clients",{"value":good})
            self.assertTrue(result["ok"])
            self.assertEqual(result["data"]["custom"],[CUSTOM])
            bad=obj.call("mcp_clients",{"value":{**good,"chatgpt":CHATGPT+"?x"}})
            self.assertFalse(bad["ok"])
            self.assertEqual(obj.call("mcp_clients",{})["data"],result["data"])
        auth=DeskAuth(self.root/"auth.sqlite3",BASE,"fixture")
        self.assertEqual(auth.client_origins,["https://chatgpt.com","https://claude.ai","https://trusted-model.example.org"])
        self.assertFalse(auth.is_allowed_callback(CUSTOM+"/"))
        self.assertFalse(auth.is_allowed_callback(CHATGPT+"-different"))

    def test_real_gemini_desk_oauth_and_rpc_for_four_clients(self):
        self.cfg.write_text(json.dumps({"claude":True,"chatgpt":CHATGPT,"custom":[CUSTOM]}))
        auth=DeskAuth(self.root/"auth.sqlite3",BASE,"fixture")
        workspace=Workspace(self.root/"workspace",self.root/"backup")
        gate=Gate(workspace,self.root/"state")
        self.addCleanup(gate.tasks.shutdown)
        app=make_app(BASE,41122,auth,gate)
        with TestClient(app,base_url=BASE) as http:
            headers={"Accept":"application/json, text/event-stream"}
            md=http.get("/.well-known/oauth-protected-resource/mcp")
            self.assertEqual(md.json()["resource"],BASE+"/mcp")
            record=http.get("/.well-known/oauth-authorization-server").json()
            self.assertIn("S256",record["code_challenge_methods_supported"])
            self.assertEqual(http.post("/mcp",headers=headers,json={"jsonrpc":"2.0","id":1,"method":"tools/list"}).status_code,401)
            for bad in [CHATGPT+"bad",CLAUDE+"/other",CUSTOM+"?x=1"]:
                rej=http.post("/register",json={"redirect_uris":[bad],"token_endpoint_auth_method":"client_secret_post"})
                self.assertEqual(rej.status_code,400)
                self.assertEqual(rej.json()["error"],"invalid_redirect_uri")
            tokens=[]
            for uri, origin in [(GOOGLE,"https://gemini.google.com"),(CHATGPT,"https://chatgpt.com"),
                                (CLAUDE,"https://claude.ai"),(CUSTOM,"https://trusted-model.example.org")]:
                with self.subTest(client=origin):
                    token=self.authorize(http,auth,uri)
                    h={**headers,"Origin":origin,"Authorization":"Bearer "+token["access_token"]}
                    result=http.post("/mcp",headers=h,json={"jsonrpc":"2.0","id":2,"method":"tools/list"})
                    self.assertEqual(result.status_code,200,result.text)
                    self.assertIn("list_files",[t["name"] for t in result.json()["result"]["tools"]])
                    forbidden=http.post("/mcp",headers={**h,"Origin":"https://unexpected.example.org"},
                                        json={"jsonrpc":"2.0","id":3,"method":"tools/list"})
                    self.assertEqual(forbidden.status_code,403)
                    tokens.append(token)
            links=set(auth.connections())
            self.assertEqual(len(links),4)
            # Removing the newly approved callback refuses future pairing after restart;
            # other grants remain; explicit unlink removes only the chosen connection.
            self.cfg.write_text(json.dumps({"claude":False,"chatgpt":"","custom":[]}))
            restarted=DeskAuth(self.root/"auth.sqlite3",BASE,"fixture")
            self.assertFalse(restarted.is_allowed_callback(CLAUDE))
            self.assertEqual(set(restarted.connections()),links)
            target=next(iter(links))
            restarted.remove_link(target)
            self.assertEqual(set(restarted.connections()),links-{target})
