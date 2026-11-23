"""Unit tests for Phase 1: Multi-Device ADB, Universal Device Detection, and Manufacturer Adapters."""
import tempfile, unittest
from pathlib import Path
from core.adb import AdbDevice, parse_device_line, Adb, AdbError
from core.device import DeviceInfo, identify_soc
from core.adapters import (
    get_adapter,
    XiaomiRedmiAdapter,
    SamsungAdapter,
    GooglePixelAdapter,
    MotorolaAdapter,
    OnePlusOppoRealmeAdapter,
    NothingAdapter,
    GenericAndroidAdapter
)
from core import parsers as P


class MultiDeviceAdbTests(unittest.TestCase):
    def test_parse_usb_device(self):
        line = "25028RN03I            device product:serenity_global model:Redmi_A5 device:serenity transport_id:1"
        dev = parse_device_line(line)
        self.assertIsNotNone(dev)
        self.assertEqual(dev.serial, "25028RN03I")
        self.assertEqual(dev.state, "device")
        self.assertEqual(dev.connection_type, "usb")
        self.assertEqual(dev.model, "Redmi A5")
        self.assertEqual(dev.product, "serenity global")
        self.assertEqual(dev.device_name, "serenity")
        self.assertTrue(dev.is_ready)
        self.assertIn("[USB]", dev.display_name)
        # Tuple compatibility test
        self.assertEqual(dev[0], "25028RN03I")
        self.assertEqual(dev[1], "device")
        self.assertEqual(len(dev), 3)

    def test_parse_wireless_device(self):
        line = "192.168.1.105:5555     device product:raven model:Pixel_6_Pro device:raven transport_id:2"
        dev = parse_device_line(line)
        self.assertIsNotNone(dev)
        self.assertEqual(dev.serial, "192.168.1.105:5555")
        self.assertEqual(dev.connection_type, "wireless")
        self.assertIn("[WiFi]", dev.display_name)
        self.assertTrue(dev.is_ready)

    def test_parse_emulator(self):
        line = "emulator-5554          device product:sdk_gphone64_arm64 model:sdk_gphone64_arm64 device:emulator64_arm64 transport_id:3"
        dev = parse_device_line(line)
        self.assertIsNotNone(dev)
        self.assertEqual(dev.connection_type, "emulator")
        self.assertIn("[EMU]", dev.display_name)
        self.assertTrue(dev.is_ready)

    def test_parse_unauthorized_and_offline(self):
        dev1 = parse_device_line("TEST1234              unauthorized usb:1-1 transport_id:4")
        self.assertIsNotNone(dev1)
        self.assertEqual(dev1.state, "unauthorized")
        self.assertFalse(dev1.is_ready)

        dev2 = parse_device_line("192.168.1.50:5555      offline transport_id:5")
        self.assertIsNotNone(dev2)
        self.assertEqual(dev2.state, "offline")
        self.assertFalse(dev2.is_ready)

    def test_sh_raises_when_no_device_selected(self):
        adb = Adb()
        adb.path = "fake_adb.exe"
        with self.assertRaises(AdbError):
            adb.sh("echo hello")


class UniversalDeviceDetectionTests(unittest.TestCase):
    def test_redmi_a5_unisoc_ums9230_detection(self):
        # Actual diagnostics signature of Redmi A5 ("serenity") with Unisoc T606 (ums9230)
        props = {
            "ro.board.platform": "ums9230",
            "ro.hardware": "ums9230",
            "ro.product.manufacturer": "Xiaomi",
            "ro.product.brand": "Redmi",
            "ro.product.model": "Redmi A5",
            "ro.product.device": "serenity",
            "ro.build.version.release": "15",
            "ro.build.version.sdk": "35",
            "ro.config.low_ram": "true",
            "ro.product.cpu.abi": "arm64-v8a",
        }
        cpuinfo = ["Hardware : ums9230", "CPU part : 0xd05", "CPU implementer : 0x41"]
        plat, soc = identify_soc(props, cpuinfo)
        self.assertEqual(plat, "ums9230")
        # Stage 1 fix: ums9230 is a shared codename; no marketing name may be inferred from it
        self.assertIn("ums9230", soc)
        self.assertNotIn("T606", soc)

    def test_qualcomm_soc_detection(self):
        props = {"ro.board.platform": "sm8550", "ro.soc.model": "Snapdragon 8 Gen 2", "ro.soc.manufacturer": "Qualcomm"}
        plat, soc = identify_soc(props, [])
        self.assertEqual(plat, "sm8550")
        self.assertIn("Snapdragon", soc)

    def test_mediatek_soc_detection(self):
        props = {"ro.board.platform": "mt6768", "ro.hardware": "mt6768"}
        plat, soc = identify_soc(props, [])
        self.assertEqual(plat, "mt6768")
        self.assertIn("MediaTek", soc)

    def test_google_tensor_detection(self):
        props = {"ro.board.platform": "zuma"}
        plat, soc = identify_soc(props, [])
        self.assertIn("Google Tensor", soc)

    def test_parse_static_universal(self):
        sample = """@@props
ro.product.manufacturer=Xiaomi
ro.product.brand=Redmi
ro.product.model=Redmi A5
ro.product.device=serenity
ro.build.version.release=15
ro.build.version.sdk=35
ro.board.platform=ums9230
ro.product.cpu.abi=arm64-v8a
ro.config.low_ram=true
ro.build.display.id=AP3A.240905.015
@@cpuinfo
Hardware : ums9230
@@nproc
8
@@gpu
GLES: ARM Mali-G57
@@vm
60
lz4
@@root
su_none
@@df
Filesystem 1K-blocks Used Available Use% Mounted on
/dev/block/dm-9 51000000 30000000 20500000 60% /data
"""
        res = P.parse_static(sample, serial="25028RN03I")
        self.assertTrue(res["compat_ok"])
        dev = res["device_info"]
        self.assertIsInstance(dev, DeviceInfo)
        self.assertEqual(dev.manufacturer, "Xiaomi")
        self.assertEqual(dev.model, "Redmi A5")
        self.assertEqual(dev.codename, "serenity")
        self.assertEqual(dev.sdk_version, 35)
        self.assertTrue(dev.is_low_ram)
        self.assertFalse(dev.is_root)
        self.assertNotIn("T606", dev.soc_model)   # Stage 1 fix: no guessed marketing name
        self.assertEqual(dev.soc_source, "raw-identifier")
        self.assertEqual(dev.soc_published, "Unisoc T7250")   # vendor-published spec, labelled separately
        self.assertIn("Xiaomi", dev.soc_published_source)
        self.assertEqual(dev.cpu_cores, 8)

        # Check resolved adapter
        adapter = res["adapter"]
        self.assertIsInstance(adapter, XiaomiRedmiAdapter)
        self.assertIn("Redmi Go Adapter", adapter.get_display_badge())


class ManufacturerAdapterTests(unittest.TestCase):
    def test_xiaomi_adapter_capabilities(self):
        dev = DeviceInfo(manufacturer="Xiaomi", brand="Redmi", model="Redmi A5", is_low_ram=True, soc_model="Unisoc T606")
        adapter = get_adapter(dev)
        self.assertIsInstance(adapter, XiaomiRedmiAdapter)
        caps = adapter.detect_capabilities()
        names = [c.name for c in caps]
        self.assertIn("Xiaomi Android Go Edition", names)
        self.assertIn("Speaker Dust/Water Ejection", names)

    def test_samsung_adapter(self):
        dev = DeviceInfo(manufacturer="Samsung", brand="Samsung", model="Galaxy S23", props={"ro.build.version.oneui": "150000", "ro.boot.warranty_bit": "0"})
        adapter = get_adapter(dev)
        self.assertIsInstance(adapter, SamsungAdapter)
        caps = adapter.detect_capabilities()
        statuses = {c.name: c.status for c in caps}
        self.assertIn("Samsung Knox", statuses)
        self.assertEqual(statuses["Samsung Knox"], "Valid (0x0)")

    def test_pixel_adapter(self):
        dev = DeviceInfo(manufacturer="Google", brand="Google", model="Pixel 8", hardware_platform="zuma", soc_model="Google Tensor G3")
        adapter = get_adapter(dev)
        self.assertIsInstance(adapter, GooglePixelAdapter)
        self.assertEqual(adapter.adapter_id, "google")

    def test_generic_fallback(self):
        dev = DeviceInfo(manufacturer="Sony", brand="Xperia", model="Xperia 1 V")
        adapter = get_adapter(dev)
        self.assertIsInstance(adapter, GenericAndroidAdapter)
        self.assertEqual(adapter.adapter_id, "generic")


if __name__ == "__main__":
    unittest.main()
