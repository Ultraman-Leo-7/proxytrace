import json
import unittest
from unittest.mock import patch

from proxytrace import mihomo
from proxytrace.config import DEFAULTS, LEGACY_PIPE_NAME


SERVICE_PIPE = "verge-mihomo-production-" + "a" * 64
SIDECAR_PIPE = "verge-mihomo-sidecar-release-" + "b" * 64
SNAPSHOT = {"connections": [], "uploadTotal": 42, "downloadTotal": 84}


def response(data):
    return b"HTTP/1.1 200 OK\r\n\r\n" + json.dumps(data).encode("utf-8")


class MihomoClientTest(unittest.TestCase):
    def setUp(self):
        with patch.object(mihomo, "_PIPE_READY", True):
            self.client = mihomo.MihomoClient(dict(DEFAULTS, secret="test-secret"))

    def test_legacy_pipe_still_works_without_discovery(self):
        with patch.object(mihomo, "pipe_request", create=True, return_value=response(SNAPSHOT)) as request:
            with patch.object(mihomo.os, "listdir") as listdir:
                self.assertEqual(self.client.get_connections(), SNAPSHOT)
        self.assertEqual(request.call_args[0][0], LEGACY_PIPE_NAME)
        listdir.assert_not_called()

    def test_discovers_service_pipe_and_reuses_it(self):
        with patch.object(mihomo, "pipe_request", create=True) as request:
            request.side_effect = [ConnectionError("missing"), response(SNAPSHOT), response(SNAPSHOT)]
            with patch.object(mihomo.os, "listdir", return_value=[SIDECAR_PIPE, SERVICE_PIPE]) as listdir:
                self.assertEqual(self.client.get_connections(), SNAPSHOT)
                self.assertEqual(self.client.get_connections(), SNAPSHOT)
        listdir.assert_called_once_with(mihomo._PIPE_DIRECTORY)
        calls = [call[0] for call in request.call_args_list]
        self.assertEqual([name for name, _ in calls], [LEGACY_PIPE_NAME, SERVICE_PIPE, SERVICE_PIPE])
        self.assertIn(b"Authorization: Bearer test-secret", calls[0][1])
        self.assertNotIn(b"Authorization:", calls[1][1])

    def test_rediscovers_pipe_after_core_switch(self):
        self.client.pipe_name = SERVICE_PIPE
        unrelated_pipe = "verge-mihomo-other-" + "c" * 64
        with patch.object(mihomo, "pipe_request", create=True) as request:
            request.side_effect = [ConnectionError("closed"), ConnectionError("missing"), response(SNAPSHOT)]
            with patch.object(mihomo.os, "listdir", return_value=[SERVICE_PIPE, unrelated_pipe, SIDECAR_PIPE]):
                self.assertEqual(self.client.get_connections(), SNAPSHOT)
        self.assertEqual([call[0][0] for call in request.call_args_list],
                         [SERVICE_PIPE, LEGACY_PIPE_NAME, SIDECAR_PIPE])
        self.assertEqual(self.client.pipe_name, SIDECAR_PIPE)

    def test_explicit_pipe_configuration_does_not_discover(self):
        settings = [
            {"transport": "pipe", "pipe_name": LEGACY_PIPE_NAME},
            {"transport": "auto", "pipe_name": "custom"},
        ]
        for cfg in settings:
            with self.subTest(cfg=cfg):
                with patch.object(mihomo, "_PIPE_READY", True):
                    client = mihomo.MihomoClient(cfg)
                with patch.object(mihomo, "pipe_request", create=True, side_effect=ConnectionError("missing")):
                    with patch.object(mihomo.os, "listdir") as listdir:
                        with self.assertRaises(ConnectionError):
                            client.get_connections()
                listdir.assert_not_called()

    def test_tcp_does_not_discover_pipes(self):
        client = mihomo.MihomoClient({"transport": "tcp"})
        with patch.object(client, "_get_tcp", return_value=(200, {}, json.dumps(SNAPSHOT).encode())) as tcp:
            with patch.object(mihomo.os, "listdir") as listdir:
                self.assertEqual(client.get_connections(), SNAPSHOT)
        tcp.assert_called_once_with("/connections")
        listdir.assert_not_called()
