import re
from pathlib import Path
from string import Template
import unittest

from runtime.addon import JOB_TTL, PORT, QUEUE_PATH


ROOT = Path(__file__).resolve().parents[1]
TOKENS = {
    "address": "172.30.32.2",
    "gateway": "172.30.32.1",
    "port": PORT,
    "hostname": "local-ha-samsung-print",
    "fqdn": "local-ha-samsung-print.local.hass.io",
    "socket": "/tmp/private/run/cups.sock",
    "queue_path": QUEUE_PATH,
    "root": "/tmp/private",
    "request_root": "/tmp/private/spool",
    "temp_dir": "/tmp/private/spool/tmp",
    "job_ttl": JOB_TTL,
}


def rendered(name):
    template = (ROOT / "runtime" / name).read_text(encoding="utf-8")
    return Template(template).substitute(TOKENS)


def block(config, kind, name):
    pattern = rf"<{kind} {re.escape(name)}>\n(.*?)</{kind}>"
    match = re.search(pattern, config, re.DOTALL)
    if match is None:
        raise AssertionError(f"missing {kind} {name}")
    return match.group(1)


def directives(config, name):
    return re.findall(rf"^\s*{re.escape(name)}\s+(.+)$", config, re.MULTILINE)


class PolicyTests(unittest.TestCase):
    def setUp(self):
        self.config = rendered("cupsd.conf.in")
        self.files = rendered("cups-files.conf.in")

    def test_listeners_and_names_are_exact(self):
        self.assertEqual(directives(self.config, "Listen"), [
            f"{TOKENS['address']}:{PORT}", TOKENS["socket"]
        ])
        self.assertEqual(directives(self.config, "ServerName"), [TOKENS["fqdn"]])
        self.assertEqual(directives(self.config, "ServerAlias"), [TOKENS["hostname"]])

    def test_queue_is_the_only_network_post_location(self):
        self.assertEqual(re.findall(r"^<Location (.+)>$", self.config, re.MULTILINE),
                         ["/", QUEUE_PATH])
        root = block(self.config, "Location", "/")
        self.assertEqual(directives(root, "Allow"), ["localhost"])
        queue = block(self.config, "Location", QUEUE_PATH)
        post = block(queue, "Limit", "POST")
        other = block(queue, "LimitExcept", "POST")
        for section in (root, post, other):
            self.assertEqual(directives(section, "Order"), ["deny,allow"])
            self.assertEqual(directives(section, "Deny"), ["all"])
        self.assertEqual(directives(post, "Allow"), ["localhost", TOKENS["gateway"]])
        self.assertEqual(directives(other, "Allow"), ["localhost"])

    def test_only_five_remote_operations_and_local_admin(self):
        policy = block(self.config, "Policy", "bridge")
        operations = "Get-Printer-Attributes Validate-Job Print-Job Get-Job-Attributes Cancel-Job"
        self.assertEqual(re.findall(r"^\s*<Limit (.+)>$", policy, re.MULTILINE),
                         [operations, "All"])
        allowed = block(policy, "Limit", operations)
        admin = block(policy, "Limit", "All")
        for section in (allowed, admin):
            self.assertEqual(directives(section, "Order"), ["deny,allow"])
            self.assertEqual(directives(section, "Deny"), ["all"])
            self.assertEqual(directives(section, "Satisfy"), ["all"])
        self.assertEqual(directives(allowed, "Allow"), ["localhost", TOKENS["gateway"]])
        self.assertEqual(directives(admin, "Allow"), ["localhost"])
        self.assertEqual(directives(admin, "AuthType"), ["Default"])
        self.assertEqual(directives(admin, "Require"), ["user @SYSTEM"])
        self.assertEqual(directives(self.config, "DefaultPolicy"), ["bridge"])

    def test_privacy_and_limits(self):
        expected = {
            "Browsing": "No", "WebInterface": "No", "LogLevel": "debug",
            "LogDebugHistory": "0", "PreserveJobFiles": "No",
            "PreserveJobHistory": "No", "MaxJobs": "2", "LimitRequestBody": "8388608",
            "MaxClients": "12", "MaxClientsPerHost": "6", "MaxCopies": "1",
            "DefaultPaperSize": "None", "DefaultShared": "No",
            "MaxJobTime": str(JOB_TTL), "MaxHoldTime": str(JOB_TTL),
            "Timeout": "30", "FilterNice": "10", "ErrorPolicy": "abort-job",
        }
        for name, value in expected.items():
            with self.subTest(directive=name):
                self.assertEqual(directives(self.config, name), [value])
        self.assertNotRegex(self.config, r"(?im)^\s*(?:Default)?(?:Media|PageSize)\b")

    def test_private_paths_and_installed_backend(self):
        expected = {
            "ServerRoot": "/tmp/private/etc", "CacheDir": "/tmp/private/cache",
            "RequestRoot": "/tmp/private/spool", "TempDir": "/tmp/private/spool/tmp",
            "StateDir": "/tmp/private/run", "ServerKeychain": "/tmp/private/tls",
            "ServerBin": "/usr/lib/cups", "SystemGroup": "root",
            "FatalErrors": "config permissions listen", "FileDevice": "No",
            "AccessLog": "/dev/null", "PageLog": "/dev/null", "ErrorLog": "stderr",
        }
        for name, value in expected.items():
            with self.subTest(directive=name):
                self.assertEqual(directives(self.files, name), [value])


if __name__ == "__main__":
    unittest.main()
