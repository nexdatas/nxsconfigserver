#!/usr/bin/env python
#   This file is part of nexdatas - Tango Server for NeXus data writer
#
#    Copyright (C) 2012-2026 DESY, Jan Kotanski <jkotan@mail.desy.de>
#
#    nexdatas is free software: you can redistribute it and/or modify
#    it under the terms of the GNU General Public License as published by
#    the Free Software Foundation, either version 3 of the License, or
#    (at your option) any later version.
#
#    nexdatas is distributed in the hope that it will be useful,
#    but WITHOUT ANY WARRANTY; without even the implied warranty of
#    MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#    GNU General Public License for more details.
#
#    You should have received a copy of the GNU General Public License
#    along with nexdatas.  If not, see <http://www.gnu.org/licenses/>.
#
# unittests of the configuration directory, i.e. without MySQL
#
import json
import multiprocessing
import os
import shutil
import tempfile
import unittest

from nxsconfigserver.FileDataBase import FileDataBase
from nxsconfigserver.XMLConfigurator import XMLConfigurator
from nxsconfigserver.Errors import NonregisteredDBRecordError

COMP = ('<?xml version="1.0"?><definition><group type="NXentry" name="e">'
        '<field name="f">$datasources.%s</field></group></definition>')
DS = ('<?xml version="1.0"?><definition><datasource name="%s" type="CLIENT">'
      '<record name="r_%s"/></datasource></definition>')


def store_many(directory, prefix, number):
    """ stores components in another process """
    db = FileDataBase()
    db.connect({"directory": directory})
    for i in range(number):
        db.storeComponent("%s%d" % (prefix, i), "<definition/>")


class FileDataBaseTest(unittest.TestCase):
    """ the records and the revision as in MYSQLDataBase """

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="nxsconfig_")
        self.db = FileDataBase()
        self.db.connect({"directory": self.dir})

    def tearDown(self):
        shutil.rmtree(self.dir)

    def test_layout(self):
        for sub in ("components", "datasources", "selections"):
            self.assertTrue(os.path.isdir(os.path.join(self.dir, sub)))
        self.assertEqual(self.db.version(), "0")
        self.db.storeComponent("cp1", "<definition/>")
        self.db.storeDataSource("ds1", DS % ("ds1", "ds1"))
        self.db.storeSelection("sel1", '{"a": 1}')
        self.assertTrue(os.path.isfile(
            os.path.join(self.dir, "components", "cp1.xml")))
        self.assertTrue(os.path.isfile(
            os.path.join(self.dir, "datasources", "ds1.ds.xml")))
        self.assertTrue(os.path.isfile(
            os.path.join(self.dir, "selections", "sel1.json")))
        # no temporary files left
        for sub in ("components", "datasources", "selections"):
            self.assertEqual(
                [fn for fn in os.listdir(os.path.join(self.dir, sub))
                 if fn.startswith(".")], [])

    def test_not_connected(self):
        db = FileDataBase()
        self.assertEqual(db.version(), None)
        self.assertEqual(db.components(["a"]), [])
        self.assertEqual(db.existingDataSources(["a"]), {})
        self.assertEqual(db.availableComponents(), [])
        self.assertEqual(db.mandatory(), [])
        # changes without a directory are errors, e.g. after a failed open
        self.assertRaises(NonregisteredDBRecordError,
                          db.storeComponent, "a", "<definition/>")
        self.assertRaises(NonregisteredDBRecordError, db.setMandatory, "a")
        self.assertRaises(ValueError, db.connect, {})

    def test_read_only(self):
        self.db.storeComponent("cp1", "<definition/>")
        os.chmod(os.path.join(self.dir, ".lock"), 0o444)
        for sub in ("", "components", "datasources", "selections"):
            os.chmod(os.path.join(self.dir, sub), 0o555)
        try:
            db = FileDataBase()
            db.connect({"directory": self.dir})
            self.assertEqual(db.components(["cp1"]), ["<definition/>"])
            if os.geteuid() != 0:
                self.assertRaises(OSError, db.storeComponent, "cp2", "x")
        finally:
            for sub in ("", "components", "datasources", "selections"):
                os.chmod(os.path.join(self.dir, sub), 0o755)

    def test_mode_kept(self):
        self.db.storeComponent("cp1", "<definition/>")
        path = os.path.join(self.dir, "components", "cp1.xml")
        os.chmod(path, 0o664)
        self.db.storeComponent("cp1", "<definition>x</definition>")
        self.assertEqual(os.stat(path).st_mode & 0o777, 0o664)

    def test_noncanonical_files(self):
        for fname in ("my comp.xml", "a+b.xml", "ok%20x.xml", "a%2fb.xml"):
            with open(os.path.join(self.dir, "components", fname), "w") as fl:
                fl.write("<definition/>")
        # only the encoded ones, which can be fetched
        self.assertEqual(self.db.availableComponents(), ["ok x"])
        self.assertEqual(self.db.components(["ok x"]), ["<definition/>"])

    def test_wrong_revision(self):
        with open(os.path.join(self.dir, "revision"), "w") as fl:
            fl.write("12a")
        self.assertRaisesRegex(NonregisteredDBRecordError, "Wrong revision",
                               self.db.storeComponent, "x", "<definition/>")
        # nothing changed
        self.assertEqual(self.db.availableComponents(), [])

    def test_wrong_mandatory(self):
        self.db.storeComponent("a", "<definition/>")
        for text in ('["a",]', '{"a": 1}'):
            with open(os.path.join(self.dir, "mandatory.json"), "w") as fl:
                fl.write(text)
            self.assertRaisesRegex(NonregisteredDBRecordError, "Wrong",
                                   self.db.deleteComponent, "a")
            self.assertRaises(NonregisteredDBRecordError,
                              self.db.setMandatory, "a")
            self.assertEqual(self.db.availableComponents(), ["a"])

    def test_stale_mandatory(self):
        self.db.storeComponent("det", "<definition/>")
        self.db.setMandatory("det")
        # removed outside the server, e.g. by git rm
        os.unlink(os.path.join(self.dir, "components", "det.xml"))
        self.db.storeComponent("det", "<definition>new</definition>")
        self.assertEqual(self.db.mandatory(), [])

    def test_not_files(self):
        os.mkdir(os.path.join(self.dir, "components", "old.xml"))
        self.assertEqual(self.db.availableComponents(), [])
        self.assertRaises(NonregisteredDBRecordError,
                          self.db.components, ["old"])

    def test_lock_mode(self):
        os.chmod(os.path.join(self.dir, "revision"), 0o664)
        os.unlink(os.path.join(self.dir, ".lock"))
        mask = os.umask(0o077)
        try:
            self.db.storeComponent("a", "<definition/>")
        finally:
            os.umask(mask)
        self.assertEqual(
            os.stat(os.path.join(self.dir, ".lock")).st_mode & 0o444, 0o444)

    def test_long_names(self):
        name = "/" * 100
        self.assertRaises(NonregisteredDBRecordError,
                          self.db.storeComponent, name, "<definition/>")
        self.assertRaises(NonregisteredDBRecordError,
                          self.db.components, [name])
        self.assertEqual(self.db.existingDataSources([name]), {})

    def test_components(self):
        self.db.storeComponent("cp1", "<definition>1</definition>")
        self.db.storeComponent("cp2", "<definition>2</definition>")
        self.assertEqual(self.db.availableComponents(), ["cp1", "cp2"])
        self.assertEqual(
            self.db.components(["cp2", "cp1", "cp2"]),
            ["<definition>2</definition>", "<definition>1</definition>",
             "<definition>2</definition>"])
        with self.assertRaisesRegex(
                NonregisteredDBRecordError,
                "Component nothere not registered in the database"):
            self.db.components(["cp1", "nothere"])
        self.db.deleteComponent("cp1")
        self.assertEqual(self.db.availableComponents(), ["cp2"])

    def test_datasources(self):
        self.db.storeDataSource("ds1", DS % ("ds1", "ds1"))
        self.db.storeDataSource("ds2", DS % ("ds2", "ds2"))
        self.assertEqual(self.db.availableDataSources(), ["ds1", "ds2"])
        self.assertEqual(self.db.dataSources(["ds2"]), [DS % ("ds2", "ds2")])
        self.assertEqual(
            self.db.existingDataSources(["ds1", "no", "ds1"]),
            {"ds1": DS % ("ds1", "ds1")})
        with self.assertRaisesRegex(
                NonregisteredDBRecordError,
                "DataSource no not registered in the database"):
            self.db.dataSources(["no"])
        self.db.deleteDataSource("ds2")
        self.assertEqual(self.db.availableDataSources(), ["ds1"])

    def test_selections(self):
        self.db.storeSelection("s1", '{"a": 1}')
        self.assertEqual(self.db.availableSelections(), ["s1"])
        self.assertEqual(self.db.selections(["s1"]), ['{"a": 1}'])
        with self.assertRaisesRegex(
                NonregisteredDBRecordError,
                "Selection s2 not registered in the database"):
            self.db.selections(["s2"])
        self.db.deleteSelection("s1")
        self.assertEqual(self.db.availableSelections(), [])

    def test_revision(self):
        rev = lambda: int(self.db.version())  # noqa: E731
        self.db.storeComponent("cp1", "<definition/>")
        self.assertEqual(rev(), 1)
        # the same content: no change
        self.db.storeComponent("cp1", "<definition/>")
        self.assertEqual(rev(), 1)
        self.db.storeComponent("cp1", "<definition>x</definition>")
        self.assertEqual(rev(), 2)
        # internal components and selections do not change it
        self.db.storeComponent("__dynamic_component__", "<definition/>")
        self.db.storeComponent("__configuration_x", "<definition/>")
        self.db.deleteComponent("__dynamic_component__")
        self.db.storeSelection("s1", "{}")
        self.db.deleteSelection("s1")
        self.assertEqual(rev(), 2)
        self.db.storeDataSource("ds1", DS % ("ds1", "ds1"))
        self.assertEqual(rev(), 3)
        self.db.storeDataSource("ds1", DS % ("ds1", "ds1"))
        self.assertEqual(rev(), 3)
        # deletions change it, not of missing ones
        self.db.deleteDataSource("ds1")
        self.assertEqual(rev(), 4)
        self.db.deleteDataSource("ds1")
        self.db.deleteComponent("nothere")
        self.assertEqual(rev(), 4)

    def test_mandatory_stale(self):
        # removed outside the server: the name removed, the revision kept
        self.db.storeComponent("cp1", "<definition/>")
        self.db.setMandatory("cp1")
        rev = int(self.db.version())
        os.unlink(os.path.join(self.dir, "components", "cp1.xml"))
        self.db.deleteComponent("cp1")
        self.assertEqual(int(self.db.version()), rev)
        with open(os.path.join(self.dir, "mandatory.json")) as fl:
            self.assertEqual(json.load(fl), [])

    def test_mandatory_wrong_names(self):
        # names of no file in a file edited by hand, e.g. an empty one
        self.db.storeComponent("cp1", "<definition/>")
        self.db.storeComponent("cp2", "<definition/>")
        with open(os.path.join(self.dir, "mandatory.json"), "w") as fl:
            json.dump(["", "x" * 300, "cp1", "cp2"], fl)
        rev = int(self.db.version())
        self.db.deleteComponent("cp1")
        self.assertEqual(int(self.db.version()), rev + 1)
        self.assertEqual(self.db.mandatory(), ["cp2"])
        with open(os.path.join(self.dir, "mandatory.json")) as fl:
            self.assertEqual(json.load(fl), ["cp2"])

    def test_mandatory(self):
        self.db.storeComponent("cp1", "<definition/>")
        self.db.storeComponent("cp2", "<definition/>")
        rev = int(self.db.version())
        self.db.setMandatory("cp2")
        self.db.setMandatory("cp2")
        self.db.setMandatory("nothere")
        self.assertEqual(self.db.mandatory(), ["cp2"])
        self.assertEqual(int(self.db.version()), rev + 1)
        self.db.setMandatory("cp1")
        self.assertEqual(sorted(self.db.mandatory()), ["cp1", "cp2"])
        self.db.unsetMandatory("cp1")
        self.db.unsetMandatory("cp1")
        self.assertEqual(self.db.mandatory(), ["cp2"])
        self.assertEqual(int(self.db.version()), rev + 3)
        # a deleted component is not mandatory any more
        self.db.deleteComponent("cp2")
        self.assertEqual(self.db.mandatory(), [])
        self.db.storeComponent("cp2", "<definition/>")
        self.assertEqual(self.db.mandatory(), [])
        with open(os.path.join(self.dir, "mandatory.json")) as fl:
            self.assertEqual(json.load(fl), [])

    def test_names(self):
        names = ["a/b", ".hidden", "..", "it's", "sp ace", "zażółć",
                 "pct%2F", "x.ds", "a\\b"]
        for i, nm in enumerate(names):
            self.db.storeComponent(nm, "<definition>%d</definition>" % i)
            self.db.storeDataSource(nm, DS % (i, i))
        self.assertEqual(self.db.availableComponents(), sorted(names))
        self.assertEqual(self.db.availableDataSources(), sorted(names))
        self.assertEqual(
            self.db.components(names),
            ["<definition>%d</definition>" % i for i in range(len(names))])
        for fname in os.listdir(os.path.join(self.dir, "components")):
            self.assertFalse(fname.startswith("."))
            self.assertNotIn("/", fname)
        self.assertRaises(NonregisteredDBRecordError,
                          self.db.storeComponent, "", "<definition/>")

    def test_content_kept(self):
        xml = '<definition>\r\n  zażółć\n\t"\'</definition>\n'
        self.db.storeComponent("cp", xml)
        self.assertEqual(self.db.components(["cp"]), [xml])

    def test_other_process(self):
        # the revision counted by all the processes, with the lock
        procs = [multiprocessing.Process(
            target=store_many, args=(self.dir, "p%d_" % i, 20))
            for i in range(3)]
        for proc in procs:
            proc.start()
        for proc in procs:
            proc.join()
        self.assertEqual(len(self.db.availableComponents()), 60)
        self.assertEqual(self.db.version(), "60")

    def test_existing_directory(self):
        # files of nxscreate, e.g. copied into the directory
        with open(os.path.join(self.dir, "components", "new.xml"), "w") as fl:
            fl.write("<definition/>")
        db = FileDataBase()
        db.connect({"directory": self.dir})
        self.assertEqual(db.availableComponents(), ["new"])
        self.assertEqual(db.version(), "0")


class XMLConfiguratorFileTest(unittest.TestCase):
    """ XMLConfigurator with a configuration directory """

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="nxsconfig_")
        self.conf = XMLConfigurator()
        self.conf.jsonsettings = json.dumps({"directory": self.dir})
        self.conf.open()

    def tearDown(self):
        self.conf.close()
        shutil.rmtree(self.dir)

    def test_configuration(self):
        conf = self.conf
        for nm in ("ds1", "ds2"):
            conf.xmlstring = DS % (nm, nm)
            conf.storeDataSource(nm)
        conf.xmlstring = COMP % "ds1"
        conf.storeComponent("cp1")
        conf.xmlstring = COMP.replace('name="f"', 'name="g"') % "ds2"
        conf.storeComponent("cp2")
        conf.setMandatoryComponents(["cp2"])
        self.assertEqual(sorted(conf.availableComponents()), ["cp1", "cp2"])
        self.assertEqual(conf.mandatoryComponents(), ["cp2"])
        self.assertEqual(sorted(conf.componentDataSources("cp1")), ["ds1"])
        conf.createConfiguration(["cp1"])
        xml = conf.xmlstring
        # with the mandatory cp2
        self.assertIn('<datasource name="ds1" type="CLIENT">', xml)
        self.assertIn('<datasource name="ds2" type="CLIENT">', xml)
        self.assertIn('<record name="r_ds2"/>', xml)
        # 2 datasources, 2 components, mandatory
        self.assertTrue(conf.version.endswith(".XCS.5"), conf.version)

    def test_selection(self):
        conf = self.conf
        conf.selection = '{"ComponentSelection": "{}"}'
        conf.storeSelection("sel")
        self.assertEqual(conf.availableSelections(), ["sel"])
        self.assertEqual(conf.selections(["sel"]),
                         ['{"ComponentSelection": "{}"}'])

    def test_failed_open(self):
        # not connected after a failed open, i.e. the old directory is not
        # used any more
        self.conf.xmlstring = "<definition/>"
        self.conf.storeComponent("cp1")
        blocker = os.path.join(self.dir, "file")
        with open(blocker, "w") as fl:
            fl.write("x")
        self.conf.jsonsettings = json.dumps({"directory": blocker + "/sub"})
        self.assertRaises(OSError, self.conf.open)
        # reads and changes are errors, not empty or lost
        self.assertRaises(NonregisteredDBRecordError,
                          self.conf.availableComponents)
        self.assertRaises(NonregisteredDBRecordError,
                          self.conf.storeComponent, "cp2")
        self.assertRaises(NonregisteredDBRecordError,
                          self.conf.deleteComponent, "cp1")
        # and again with the directory
        self.conf.jsonsettings = json.dumps({"directory": self.dir})
        self.conf.open()
        self.assertEqual(self.conf.availableComponents(), ["cp1"])

    def test_empty_directory(self):
        # the error of FileDataBase, not of MySQL
        self.conf.jsonsettings = json.dumps({"directory": ""})
        self.assertRaisesRegex(ValueError, "no directory", self.conf.open)

    def test_selected(self):
        sel = FileDataBase.isSelected
        self.assertTrue(sel({"directory": "/a"}))
        self.assertTrue(sel({"directory": "/a", "database": "x"}))
        # an error of FileDataBase
        self.assertTrue(sel({"directory": ""}))
        self.assertTrue(sel({"directory": None}))
        # MySQL arguments, e.g. of a template
        self.assertFalse(sel({"directory": None, "database": "x"}))
        self.assertFalse(sel({"database": "x"}))
        self.assertFalse(sel({}))

    def test_switch_back(self):
        # another directory and back to MySQL settings switch the backend
        other = tempfile.mkdtemp(prefix="nxsconfig_")
        try:
            self.conf.xmlstring = "<definition/>"
            self.conf.storeComponent("cp1")
            self.conf.jsonsettings = json.dumps({"directory": other})
            self.conf.open()
            self.assertEqual(self.conf.availableComponents(), [])
        finally:
            shutil.rmtree(other)


if __name__ == '__main__':
    unittest.main()
