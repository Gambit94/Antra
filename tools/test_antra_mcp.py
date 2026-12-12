import json
import socket
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from tools import antra_mcp as m


class Connector(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory(dir="/tmp")
        self.addCleanup(d.cleanup)
        p = patch.object(m,"DATA",Path(d.name))
        p.start()
        self.addCleanup(p.stop)
        (m.DATA/"agent").mkdir(mode=0o700)

    def test_handshake(self):
        self.assertIn("tools",m.dispatch({"id":1,"method":"initialize"})["result"]["capabilities"])
        self.assertIsNone(m.dispatch({"method":"notifications/initialized"}))
        self.assertEqual(len(m.dispatch({"id":2,"method":"tools/list"})["result"]["tools"]),31)

    def test_offline(self):
        (m.DATA/"config.json").write_text('{"download_path":"Music","token":"private"}')
        self.assertEqual(json.loads(m.invoke("status",{})),dict(live=False,folder="Music",format=None))
        with self.assertRaises(ValueError):
            m.invoke("resume",{})

    def test_guard(self):
        for tool,args in [("cancel",{}),("version_keep",dict(confirm=False,index=1,id="group")),
                          ("status",dict(tool="download")),("player",dict(kind="shell"))]:
            with self.assertRaises(ValueError):
                m.invoke(tool,args)

    def test_socket(self):
        client, server = socket.socketpair()
        with patch.object(socket.socket,"connect") as connect, patch.object(m.socket,"socket",return_value=client):
            request=[]
            def respond():
                with server as conn:
                    request.append(json.loads(conn.recv(1024)))
                    conn.sendall(b'{"result":{"id":"123","token":"hidden","audio_url":"private"}}\n')
            thread=threading.Thread(target=respond,daemon=True)
            thread.start()
            args={"url":"https://tidal.com/browse/album/123"}
            self.assertEqual(json.loads(m.invoke("download",args)),{"id":"123"})
            connect.assert_called_once_with(str(m.DATA/"agent/antra.sock"))
            thread.join(1)
            self.assertEqual(request,[dict(tool="download",**args)])
