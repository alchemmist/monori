import unittest

from release import TAURI, plist, settings, verify_info


class ReleaseTest(unittest.TestCase):
    def test_build_numbers(self):
        for number in ["0", "01", "10000", "", "１", "1.1", "1\n", "-1"]:
            with self.subTest(number=number), self.assertRaises(ValueError):
                settings(True, number)
        self.assertEqual(settings(True, "23")["bundle"]["iOS"]["bundleVersion"], "23")
        self.assertEqual(settings(False, None)["identifier"], "io.monori.app.debug")

    def test_release_metadata(self):
        config = settings(True, "23")
        info = {
            "CFBundleIdentifier": "io.monori.app",
            "CFBundleShortVersionString": config["version"],
            "CFBundleVersion": "23",
            "MinimumOSVersion": "16.0",
            "DTPlatformName": "iphoneos",
            **plist(TAURI / "Info.ios.plist"),
        }
        verify_info(info, config, True)
        for key, invalid in {
            "CFBundleIdentifier": "io.monori.app.debug",
            "CFBundleShortVersionString": "0.0.0-beta",
            "CFBundleVersion": "22",
            "MinimumOSVersion": "15.0",
            "DTPlatformName": "iphonesimulator",
            "NSFaceIDUsageDescription": "",
            "NSAppTransportSecurity": {"NSAllowsArbitraryLoads": True},
        }.items():
            with self.subTest(key=key), self.assertRaises(ValueError):
                verify_info({**info, key: invalid}, config, True)

    def test_privacy_manifest(self):
        privacy = plist(TAURI / "PrivacyInfo.xcprivacy")
        self.assertIs(privacy["NSPrivacyTracking"], False)
        self.assertEqual(privacy["NSPrivacyTrackingDomains"], [])
        for data in privacy["NSPrivacyCollectedDataTypes"]:
            self.assertIs(data["NSPrivacyCollectedDataTypeTracking"], False)
            self.assertEqual(
                data["NSPrivacyCollectedDataTypePurposes"],
                ["NSPrivacyCollectedDataTypePurposeAppFunctionality"],
            )
        for api in privacy["NSPrivacyAccessedAPITypes"]:
            self.assertTrue(api["NSPrivacyAccessedAPITypeReasons"])

    def test_entitlements(self):
        from release import entitlements

        self.assertEqual(entitlements(False)["aps-environment"], "development")
        self.assertEqual(entitlements(True)["aps-environment"], "production")
        self.assertNotIn("get-task-allow", entitlements(True))
        self.assertEqual(entitlements(True, personal=True), {})
        self.assertRaises(ValueError, entitlements, False, personal=True)
