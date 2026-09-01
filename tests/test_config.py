"""运行时配置测试。"""
from __future__ import annotations

import unittest

from config import load_mysql_settings


class MySQLSettingsTests(unittest.TestCase):
    def test_mysql_variables_are_used_as_fallback(self) -> None:
        settings = load_mysql_settings(
            {
                "MYSQL_HOST": "mysql.internal",
                "MYSQL_PORT": "3307",
                "MYSQL_USER": "support_user",
                "MYSQL_PASSWORD": "legacy-password",
                "MYSQL_DATABASE": "learning",
                "MYSQL_CHARSET": "utf8",
                "MYSQL_CONNECT_TIMEOUT": "9",
            }
        )

        self.assertEqual(settings.host, "mysql.internal")
        self.assertEqual(settings.port, 3307)
        self.assertEqual(settings.user, "support_user")
        self.assertEqual(settings.password, "legacy-password")
        self.assertEqual(settings.database, "learning")
        self.assertEqual(settings.charset, "utf8")
        self.assertEqual(settings.connect_timeout, 9)

    def test_support_ops_variables_take_precedence(self) -> None:
        settings = load_mysql_settings(
            {
                "SUPPORT_OPS_MYSQL_HOST": "support-db.internal",
                "SUPPORT_OPS_MYSQL_PORT": "4406",
                "SUPPORT_OPS_MYSQL_USER": "support_user",
                "SUPPORT_OPS_MYSQL_PASSWORD": "",
                "SUPPORT_OPS_MYSQL_DATABASE": "support_ops",
                "SUPPORT_OPS_MYSQL_CHARSET": "utf8mb4",
                "SUPPORT_OPS_MYSQL_CONNECT_TIMEOUT": "7",
                "MYSQL_HOST": "legacy-db.internal",
                "MYSQL_PORT": "3307",
                "MYSQL_USER": "legacy_user",
                "MYSQL_PASSWORD": "legacy-password",
                "MYSQL_DATABASE": "legacy_database",
                "MYSQL_CHARSET": "utf8",
                "MYSQL_CONNECT_TIMEOUT": "9",
            }
        )

        self.assertEqual(settings.host, "support-db.internal")
        self.assertEqual(settings.port, 4406)
        self.assertEqual(settings.user, "support_user")
        self.assertEqual(settings.password, "")
        self.assertEqual(settings.database, "support_ops")
        self.assertEqual(settings.charset, "utf8mb4")
        self.assertEqual(settings.connect_timeout, 7)


if __name__ == "__main__":
    unittest.main()
