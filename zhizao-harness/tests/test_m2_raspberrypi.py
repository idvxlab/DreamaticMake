"""No network. Model facts, family CAD links and immutable evidence are separate."""
from email.message import Message
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from urllib.error import HTTPError
from zipfile import ZipFile

from zhizao import m2_raspberrypi as pi, m2_research as research, m2_sources as sources
from zhizao.m2_sources_fields import manufacturer_ratings


PIP = "https://pip.raspberrypi.com/documents/RP-123456-DS"
CAD = ("https://pip-assets.raspberrypi.com/categories/100-raspberry-pi-pico/"
       "documents/RP-123456-DS-3-Board-step.zip")
STEP = b"ISO-10303-21;\nHEADER;\nENDSEC;\nDATA;\nENDSEC;\nEND-ISO-10303-21;"


def fixture():
    rows=["== Models",".Chip, memory, and storage for each Pico-series model",
          "|===","|Model|SoC|Memory|Storage"]
    tables=[]
    for gen,chip in [(1,"RP2222"),(2,"RP3333")]:
        base="Pico"+(" 2" if gen==2 else "")
        tables.extend([f"[[pico{gen}-variants]]","|===","| |Wireless | Headers"])
        for radio in [False,True]:
            for header in [False,True]:
                name=base+(" W" if radio else "")
                if header:
                    name+=(" with headers" if gen==2 else "H" if radio else " H")
                rows.extend(["| Raspberry Pi "+name,
                             "| xref:../microcontrollers/microcontroller-chips.adoc["+chip+"]","| 96 kB","| 7 MB"])
                tables.extend(["|Raspberry Pi *"+name+"*","|Yes (Wi-Fi and Bluetooth)" if radio else "|No",
                               "|Yes (presoldered)" if header else "|No"])
        tables.append("|===")
        for radio in ["non-wireless","wireless"]:
            tables.extend(["[["+radio+"_pico"+("2" if gen==2 else "")+"]]",
                           "=== "+radio.capitalize()+" Raspberry Pi "+base+" boards","==== Key features",
                           "** Drag-and-drop programming using mass storage over USB.",
                           "** 17 multi-function GPIO pins.","** 8 PWM channels","==== Resources"])
            if gen==1 and radio=="non-wireless":
                tables.extend(["* "+PIP+"[STEP file]: board model.",
                               "* "+PIP[:-2]+"CA[Design files]: not CAD."])
    return "\n".join([*rows,"|===",*tables,"== Software utilities",
                      "* "+PIP+"[STEP file]: unrelated."]).encode()


def pack(*items):
    result=BytesIO()
    with ZipFile(result,"w") as archive:
        for key,data in items:
            archive.writestr(key,data)
    return result.getvalue()


class Pico(TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(TemporaryDirectory()))
        self.fetch=self.enterContext(patch.object(sources,"fetch",return_value=fixture()))
        self.resolve=self.enterContext(patch.object(sources,"raspberrypi_location",return_value=CAD))

    def search(self,q):
        return research.search(self.root,q,publisher=pi.SITE)

    def test_user_query_filters_the_public_table_and_uses_only_a_fixed_source(self):
        self.assertEqual(self.search("轴承")["status"],"no_match")
        self.fetch.assert_not_called()
        rows=self.search("Raspberry Pi Pico H")["results"]
        self.assertEqual([r["catalog_model"] for r in rows],["Raspberry Pi Pico H"])
        self.assertNotIn("fields",rows[0])
        self.assertEqual(rows[0]["kind"],"lead")
        self.assertEqual(self.search("Pico WH")["results"][0]["catalog_model"],"Raspberry Pi Pico WH")
        self.assertEqual(self.search("Pico 2 W with headers")["results"][0]["catalog_model"],
                         "Raspberry Pi Pico 2 W with headers")
        self.assertEqual(len(self.search("RP3333")["results"]),4)
        self.assertFalse(self.search("Pico H 不带排针")["results"])
        self.assertFalse(self.search("Pico 2 RP2222")["results"])
        self.assertTrue(all("headers" not in r["title"] and not r["catalog_model"].endswith("H")
                            for r in self.search("树莓派 Pico 无排针")["results"]))
        self.fetch.assert_called_once_with(pi.INDEX)
        self.resolve.assert_not_called()

    def test_public_page_is_only_a_directory_each_version_is_variant_specific(self):
        directory=research.read(self.root,pi.PAGE)
        self.assertEqual(directory["scope"],"publisher_guidance")
        self.assertEqual(directory["fields"],[])
        self.assertEqual(len(directory["links"]),8)
        self.resolve.assert_not_called()
        docs={r["title"]:research.read(self.root,r["url"]) for r in directory["links"]}
        self.assertEqual(len({doc["version"] for doc in docs.values()}),8)
        for name,doc in docs.items():
            self.assertEqual(doc["status"],"ok",doc)
            self.assertEqual(doc["model"],name)
            self.assertEqual(doc["source_url"],pi.INDEX)
            self.assertEqual(doc["chipset"],"RP3333" if "Pico 2" in name else "RP2222")
            self.assertEqual([f["values"] for f in doc["fields"]],[[96],[7],[17],[8]])
            caps={r["key"]:r["value"] for r in manufacturer_ratings(doc)}
            self.assertEqual(caps["pre_soldered_headers"],name.endswith(("H","with headers")))
            self.assertTrue(caps["usb_program"])
            self.assertNotIn("headers_down",caps)
            self.assertNotIn("headers_up",caps)
            self.assertNotIn("pin_pitch",caps)
            research.verify_snapshot(doc)
            self.assertEqual(research.load(self.root,doc["version"])["fields"],doc["fields"])
            self.assertTrue(research.read(self.root,doc["url"])["cached"])
            if name in ("Raspberry Pi Pico","Raspberry Pi Pico H"):
                link,=doc["links"]
                self.assertEqual(link["source"],PIP)
                self.assertEqual(link["url"],CAD)
                self.assertEqual(link["scope"],"family_candidate")
                self.assertIs(link["variant_confirmed"],False)
            else:
                self.assertFalse(doc["links"])
        self.assertEqual([r["model"] for r in research.lookup(self.root,"Pico H")],["Raspberry Pi Pico H"])
        self.assertEqual(self.resolve.call_count,2)

    def test_duplicate_wrong_header_or_missing_row_cannot_renew_an_old_snapshot(self):
        address=pi.reference("Raspberry Pi Pico H")
        original=research.read(self.root,address)
        for broken in (fixture().replace(b"|Yes (presoldered)",b"|No",1),
                       fixture().replace(b"| Raspberry Pi Pico H\n",b"| Raspberry Pi Pico\n",1),
                       fixture().replace(b"[[pico1-variants]]",b"",1),
                       fixture().replace(b"| 96 kB\n",b"",1)):
            self.fetch.return_value=broken
            stale=research.read(self.root,address,refresh=True)
            self.assertEqual(stale["status"],"stale")
            self.assertEqual(stale["links"],[])
            self.assertEqual(stale["fields"],[])
            self.assertEqual(research.freshness(self.root,address),"stale")
            self.assertTrue(research.load(self.root,original["version"])["pre_soldered_headers"])
        self.fetch.return_value=fixture().replace(b"** 17 multi-function",b"** 19 multi-function")
        changed=research.read(self.root,address,refresh=True)
        self.assertNotEqual(changed["version"],original["version"])
        self.assertEqual(changed["changes"][0]["label"],"GPIO pins")
        self.assertEqual(research.load(self.root,original["version"])["fields"][2]["values"],[17])

    def test_unavailable_archive_leaves_specs_and_never_substitutes_another_family(self):
        self.resolve.side_effect=ValueError("redirect_blocked")
        doc=research.read(self.root,pi.reference("Raspberry Pi Pico"))
        self.assertEqual(doc["status"],"ok")
        self.assertFalse(doc["links"])
        self.assertTrue(doc["fields"])
        self.assertIn("step_link_unavailable",doc["warnings"])
        self.fetch.return_value=fixture().replace(b"[STEP file]",b"[STEP file]x")
        self.assertFalse(research.read(self.root,doc["url"],refresh=True)["links"])
        self.resolve.assert_called_once()

    def test_unknown_variants_and_untrusted_archive_paths_never_fetch(self):
        valid=pi.reference("Raspberry Pi Pico H")
        for bad in (valid+"%20Plus",valid.replace("pico1","pico2"),valid+"?other=y",
                    pi.PAGE+"#pico1",pi.PAGE+"?q=Pico",pi.INDEX,PIP,
                    CAD.replace("step","data"),CAD+"?key=123",CAD.replace("zip","pdf"),
                    CAD.replace("pip-assets.","cdn."),CAD.replace("Board","%2fBoard"),
                    CAD.replace("Board",".."),CAD.replace("Board","test%252fBoard")):
            self.assertIsNone(sources.publisher(bad),bad)
            self.assertEqual(research.read(self.root,bad)["status"],"blocked")
            with self.assertRaises(ValueError):research.download_step(self.root,bad)
        self.fetch.assert_not_called()

    def test_named_metadata_and_license_only_with_one_real_root_step(self):
        real=("Board.step",STEP)
        metadata=("__MACOSX/._Board.step",b"\x00\x05\x16\x07more")
        license_file=("LICENSE.txt",b"terms")
        for items in [(real,),(real,metadata),(license_file,real)]:
            self.fetch.return_value=pack(*items)
            self.assertEqual(research.download_step(self.root,CAD).read_bytes(),STEP)
        for items in [(real,("second.stp",STEP)),(real,("README.txt",b"unexpected")),
                      (real,(metadata[0],STEP)),(real,("__MACOSX/._Other.step",metadata[1])),
                      (real,("LICENSE.txt",b"Z"*16385)),(real,metadata,license_file),
                      (("../Board.step",STEP),),(("Board.step",b"not a STEP"),),
                      (("Board.step",STEP.replace(b"DATA;",b"REFERENCE;")),)]:
            self.fetch.return_value=pack(*items)
            with self.assertRaises(ValueError):research.download_step(self.root,CAD)
        self.fetch.return_value=pack(real,metadata)
        with self.assertRaises(ValueError):
            research.download_step(self.root,"https://www.gobilda.com/content/step_files/test.zip")


class Pointer(TestCase):
    def test_one_location_exact_id_category_and_host_only_no_redirect_followed(self):
        with patch.object(sources,"_anonymous") as factory:
            def resolve(*values,status=302):
                headers=Message()
                for value in values:
                    headers.add_header("Location",value)
                factory.return_value.open.side_effect=HTTPError(PIP,status,"test",headers,BytesIO())
                return sources.raspberrypi_location(PIP,"Raspberry Pi Pico")
            self.assertEqual(resolve(CAD),CAD)
            factory.return_value.open.assert_called_once()
            self.assertIsNone(factory.call_args.args[0].redirect_request(None,None,302,"",{},CAD))
            for invalid in [(CAD,CAD),(CAD.replace("123456","654321"),),
                            (CAD.replace("-pico/","-pico-w/"),),(CAD+"#fragment",),
                            (CAD.replace("https:","http:"),),(CAD.replace(".com/",".com.evil/"),),
                            (CAD.replace("Board","../Board"),),(PIP,),()]:
                with self.assertRaises(ValueError):resolve(*invalid)
            with self.assertRaises(ValueError):resolve(CAD,status=403)
            factory.reset_mock()
            with self.assertRaises(ValueError):sources.raspberrypi_location(PIP+"?token=1","Raspberry Pi Pico")
            factory.assert_not_called()
