import unittest


class TaskMcpContractTests(unittest.TestCase):
    def test_health_contract_is_provider_free_and_has_no_secret_fields(self):
        from app.mcp.task_tools import task_health

        result = task_health()

        self.assertEqual(result["service"], "me3-task-mcp")
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["tools"], ["pi_status", "current_weather"])
        self.assertFalse(any("key" in name.lower() or "token" in name.lower() for name in result))

    def test_pi_status_parses_read_only_pi_signals(self):
        from app.mcp.task_tools import pi_status

        files = {
            "/proc/uptime": "123.9 42.0\n",
            "/proc/meminfo": "MemTotal: 1000 kB\nMemAvailable: 512 kB\n",
        }
        commands = {
            ("vcgencmd", "measure_temp"): "temp=34.5'C\n",
            ("vcgencmd", "get_throttled"): "throttled=0x0\n",
        }

        result = pi_status(
            read_text=lambda path: files[path],
            run_command=lambda command: commands[command],
        )

        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["temperature_c"], 34.5)
        self.assertEqual(result["throttled"], "0x0")
        self.assertEqual(result["uptime_seconds"], 123)
        self.assertEqual(result["memory_available_bytes"], 512 * 1024)
        self.assertEqual(result["unavailable"], [])

    def test_pi_status_degrades_without_leaking_command_errors(self):
        from app.mcp.task_tools import pi_status

        result = pi_status(
            read_text=lambda path: (_ for _ in ()).throw(OSError("private detail")),
            run_command=lambda command: (_ for _ in ()).throw(OSError("secret detail")),
        )

        self.assertEqual(result["status"], "degraded")
        self.assertEqual(result["unavailable"], [
            "temperature_c", "throttled", "uptime_seconds", "memory_available_bytes"
        ])
        self.assertNotIn("secret detail", repr(result))
        self.assertNotIn("private detail", repr(result))
