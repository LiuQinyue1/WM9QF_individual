"""Local-only disposable end-to-end test for the BasketLab Django server."""

import hashlib
import os
import re
import secrets
import socket
import ssl
import subprocess
import sys
import sysconfig
import time
from contextlib import contextmanager
from http.client import HTTPSConnection
from http.cookies import SimpleCookie
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlencode

PROJECT = Path(__file__).resolve().parents[1]
LOGIN = "/accounts/login/"
HOME = "/analytics/"
PING = "/accounts/session/"


def require(cond, what):
    if not cond:
        raise RuntimeError(what)


def launch(args, env, **kwargs):
    testenv = dict(env)
    if os.name=="nt":
        testenv["PYTHONPATH"] = sysconfig.get_paths()["purelib"]
    interpreter = getattr(sys, "_base_executable", sys.executable) if os.name=="nt" else sys.executable
    return subprocess.Popen([interpreter, "-B", "-u", *args], cwd=PROJECT, env=testenv,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, **kwargs)


def configure(store, env, user, password):
    fixture = """
import sys,os,django
from pathlib import Path
django.setup()
from django.conf import settings
from django.db import connections
from django.core.management import call_command
from django.contrib.auth import get_user_model
root = Path(sys.argv[1]).resolve()
assert root.parent.name.startswith('https-private-') and root == settings.STORAGE_DIR
assert Path(connections['default'].settings_dict['NAME']).resolve() == root/'database'/'baskets.sqlite3'
call_command('migrate',interactive=False,verbosity=0)
user,password = sys.stdin.read().splitlines()
get_user_model().objects.create_superuser(username=user,password=password)
connections.close_all()
"""
    with launch(["-c", fixture, str(store)], env, stdin=subprocess.PIPE) as child:
        try:
            data = child.communicate((user + "\n" + password).encode("ascii"), timeout=80)[0]
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()
            raise
        if child.returncode:
            print(data.decode("utf8", "replace").replace(password,"***").replace(user,"***")[-2000:])
            raise RuntimeError("Synthetic database creation failed")


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@contextmanager
def server(env, ca, port):
    with launch(["manage.py", "runhttps", "--port", str(port)], env,
                stdin=subprocess.DEVNULL) as child:
        try:
            for _ in range(300):
                if child.poll() is not None:
                    output = child.stdout.read().decode("utf8", "replace")
                    raise RuntimeError("Server startup failed:\n" + output[-1800:])
                if ca.is_file():
                    try:
                        with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                            break
                    except OSError:
                        pass
                time.sleep(0.10)
            else:
                raise RuntimeError("Server never accepted loopback requests")
            ca_context = ssl.create_default_context(cafile=str(ca))
            require(ca_context.check_hostname and ca_context.verify_mode == ssl.CERT_REQUIRED,
                    "Client validation disabled")
            yield ca_context
        finally:
            if child.poll() is None:
                child.terminate()
                try:
                    child.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()


def main():
    env = {k:v for k,v in os.environ.items() if not k.startswith(("BASKET_","DJANGO_","PYTHONPATH","PYTHONHOME"))}
    require((PROJECT / "manage.py").is_file(),"Project root missing")
    with TemporaryDirectory(prefix="https-private-") as temp:
        store = Path(temp)/"storage"
        ca = store/"https/BasketLab_Local_CA.crt"
        env.update(PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1", BASKET_STORAGE_DIR=str(store),
                   DJANGO_SETTINGS_MODULE="backend.settings")
        user,password = secrets.token_hex(12), secrets.token_urlsafe(30)
        configure(store, env, user, password)
        cookies = SimpleCookie()
        def request(path, status, data=None, host="127.0.0.1"):
            headers = {"Host":f"{host}:{port}", "Connection":"close"}
            method = "GET" if data is None else "POST"
            if cookies and host=="127.0.0.1":
                headers["Cookie"]="; ".join(f"{k}={v.value}" for k,v in cookies.items() if v.value)
            if method == "POST":
                headers["Origin"] = f"https://{host}:{port}"
                headers["Content-Type"]="application/x-www-form-urlencoded"
            conn = HTTPSConnection(host,port,context=context,timeout=12)
            try:
                conn.connect()
                ver = conn.sock.version()
                require(ver in ("TLSv1.2", "TLSv1.3"), "Unexpected TLS")
                conn.request(method,path,None if data is None else urlencode(data),headers)
                r=conn.getresponse()
                body=r.read()
                print(f"{ver} {host} {method} {path} {r.status}",flush=True)
                require(r.status==status, f"Expected {status} for {path}")
                if host=="127.0.0.1":
                    for cookie in r.headers.get_all("Set-Cookie", []):
                        for name, item in SimpleCookie(cookie).items():
                            cookies.pop(name, None)
                            if item.value and item["max-age"] != "0":
                                cookies[name] = item
                return body, r.headers
            finally:
                conn.close()

        def cookie_of(kind):
            keys = [c for name,c in cookies.items() if kind in name.lower() and c.value]
            require(len(keys)==1,"Missing or duplicate "+kind+" cookie")
            cookie=keys[0]
            require(cookie["secure"] and cookie["path"]=="/" and not cookie["domain"],
                    "Cookie not secure and host-scoped")
            return cookie

        def signin(check_invalid):
            body,headers=request(LOGIN,200)
            require(b"csrfmiddlewaretoken" in body and b'name="username"' in body
                    and b'name="password"' in body
                    and b'name="code"' not in body,
                    "Login fields or terminology incorrect")
            require("no-store" in headers.get("Cache-Control",""),"Login page cached")
            token = cookie_of("csrf").value
            form={"username":user,"password":password}
            if check_invalid:
                request(LOGIN,403,form)
                request(LOGIN,200,{**form,"password":secrets.token_hex(16),"csrfmiddlewaretoken":token})
                request(HOME,302)
            _,redirect=request(LOGIN,302,{**form,"csrfmiddlewaretoken":token})
            require(redirect.get("Location")==HOME,"Login did not go straight to analytics")
            session=cookie_of("session")
            require(session["httponly"] and not session["max-age"],"Unexpected session cookie attributes")
            require(cookie_of("csrf").value!=token,"CSRF token not rotated")
            _,headers=request(HOME,200)
            require("no-store" in headers.get("Cache-Control",""),"Dashboard cached")
            request(PING,200)

        port = free_port()
        with server(env,ca,port) as context:
            require(b"PRIVATE KEY" not in ca.read_bytes(), "CA file exposes a private key")
            public_digest = hashlib.sha256(ca.read_bytes()).digest()
            css,_=request("/static/css/app.css",200,host="localhost")
            require(len(css)>32, "Missing CSS")
            signin(True)
            request("/records/",200)
            first=cookie_of("session").value
        port = free_port()
        with server(env,ca,port) as context:
            require(hashlib.sha256(ca.read_bytes()).digest()==public_digest, "CA regenerated at restart")
            request(PING,401)
            _,redirect=request(HOME,302)
            require(redirect.get("Location","").startswith(LOGIN),"Expected sign-in on old session")
            signin(False)
            require(cookie_of("session").value!=first,"Session not rotated across launches")
            request("/accounts/logout/",302,{"csrfmiddlewaretoken":cookie_of("csrf").value})
            request(PING,401)
        log=(store/"logs/application.log").read_text(encoding="utf8")
        require(len(set(re.findall(r"event=server_start boot=([a-f0-9]+)",log)))==2,
                "Two launches not distinguished")
        require("reason=restart_or_legacy" in log and password not in log and first not in log,
                "Revocation evidence missing or secret logged")
    print("ALL PASS: verified TLS, hostname, CSRF, login, assets, records, revocation, re-login, logout. Test files removed.")


if __name__=="__main__":
    main()
