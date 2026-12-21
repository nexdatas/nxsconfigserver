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
# unittests of tools/copyConfiguration.py, without a database
#
import contextlib
import io
import os
import shutil
import sys
import tempfile
import unittest

from nxsconfigserver.FileDataBase import FileDataBase
from nxsconfigserver.MYSQLDataBase import MYSQLDataBase

sys.path.insert(0, os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "..", "tools"))
import copyConfiguration as cc  # noqa: E402


class CaseInsensitiveMySQL(MYSQLDataBase):
    """ MySQL database with a case-insensitive collation """

    def __init__(self, records=None):
        MYSQLDataBase.__init__(self)
        self.records = {"components": {}, "datasources": {},
                        "selections": {}}
        self.records.update(records or {})
        self.flags = set()

    def __key(self, table, name):
        for nm in self.records[table]:
            if nm.lower().rstrip() == name.lower().rstrip():
                return nm
        return name

    def __store(self, table, name, rec):
        self.records[table][self.__key(table, name)] = rec

    def __fetch(self, table, names):
        return [self.records[table][self.__key(table, nm)] for nm in names]

    def storeComponent(self, name, xml):
        self.__store("components", name, xml)

    def storeDataSource(self, name, xml):
        self.__store("datasources", name, xml)

    def storeSelection(self, name, sel):
        self.__store("selections", name, sel)

    def components(self, names):
        return self.__fetch("components", names)

    def dataSources(self, names):
        return self.__fetch("datasources", names)

    def selections(self, names):
        return self.__fetch("selections", names)

    def availableComponents(self):
        return list(self.records["components"])

    def availableDataSources(self):
        return list(self.records["datasources"])

    def availableSelections(self):
        return list(self.records["selections"])

    def setMandatory(self, name):
        # the flag of the row
        self.flags.add(self.__key("components", name))

    def unsetMandatory(self, name):
        self.flags.discard(self.__key("components", name))

    def mandatory(self):
        return list(self.flags)

    def version(self):
        return "7"


class CopyConfigurationTest(unittest.TestCase):

    def setUp(self):
        self.dirs = [tempfile.mkdtemp(prefix="nxsconfig_")
                     for _ in range(2)]
        self.src = FileDataBase()
        self.src.connect({"directory": self.dirs[0]})
        self.dst = FileDataBase()
        self.dst.connect({"directory": self.dirs[1]})
        del cc.FAILED[:]
        self.orig = cc.caseInsensitiveDirectory

    def tearDown(self):
        cc.caseInsensitiveDirectory = self.orig
        for dr in self.dirs:
            shutil.rmtree(dr)

    def copy(self, dst):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            status = cc.copy(self.src, dst)
        return status, out.getvalue()

    def test_copy(self):
        self.src.storeDataSource("ds1", "<datasource/>")
        self.src.storeComponent("Det", "<definition>1</definition>")
        self.src.storeComponent("det", "<definition>2</definition>")
        self.src.setMandatory("det")
        self.src.storeSelection("sel", "{}")
        status, out = self.copy(self.dst)
        self.assertEqual(status, 0, out)
        self.assertEqual(self.dst.availableComponents(), ["Det", "det"])
        self.assertEqual(self.dst.mandatory(), ["det"])
        self.assertEqual(self.dst.availableDataSources(), ["ds1"])
        self.assertEqual(self.dst.availableSelections(), ["sel"])

    def test_case_insensitive_directory(self):
        cc.caseInsensitiveDirectory = lambda dst: True
        self.src.storeComponent("Det", "<definition>1</definition>")
        self.src.storeComponent("det", "<definition>2</definition>")
        self.src.storeComponent("cp1", "<definition>3</definition>")
        self.src.storeComponent("ok", "<definition>4</definition>")
        # non-ASCII letters encoded in different files
        self.src.storeDataSource("Énergie", "<datasource>1</datasource>")
        self.src.storeDataSource("énergie", "<datasource>2</datasource>")
        self.dst.storeComponent("CP1", "<definition>old</definition>")
        status, out = self.copy(self.dst)
        self.assertEqual(status, 1, out)
        self.assertIn("component Det, component det, component cp1", out)
        # the ones of the target kept
        self.assertEqual(self.dst.availableComponents(), ["CP1", "ok"])
        self.assertEqual(self.dst.components(["CP1"]),
                         ["<definition>old</definition>"])
        self.assertEqual(len(self.dst.availableDataSources()), 2)

    def test_mysql_binary(self):
        # names distinguished: copied
        dst = CaseInsensitiveMySQL()
        dst._CaseInsensitiveMySQL__key = lambda table, name: name
        self.src.storeComponent("Det", "<definition>1</definition>")
        self.src.storeComponent("det", "<definition>2</definition>")
        status, out = self.copy(dst)
        self.assertEqual(status, 0, out)
        self.assertEqual(sorted(dst.records["components"]), ["Det", "det"])

    def test_mysql_case_insensitive(self):
        dst = CaseInsensitiveMySQL(
            {"components": {"CP1": "<definition>old</definition>"},
             "datasources": {}, "selections": {}})
        self.src.storeComponent("Det", "<definition>1</definition>")
        self.src.storeComponent("det", "<definition>2</definition>")
        self.src.storeComponent("cp1", "<definition>3</definition>")
        status, out = self.copy(dst)
        self.assertEqual(status, 1, out)
        # Det overwritten by det, CP1 by cp1
        self.assertIn("component Det overwritten", out)
        self.assertIn("component CP1 overwritten", out)
        self.assertNotIn("component det overwritten", out)

    def test_mysql_store_error(self):
        # a failed store reported once, not as overwritten
        dst = CaseInsensitiveMySQL(
            {"components": {"a": "<definition>old</definition>"},
             "datasources": {}, "selections": {}})

        def fail(name, xml):
            raise RuntimeError("denied")
        dst.storeComponent = fail
        self.src.storeComponent("A", "<definition>1</definition>")
        status, out = self.copy(dst)
        self.assertEqual(status, 1, out)
        self.assertIn("component A not stored: denied", out)
        self.assertNotIn("overwritten in the target", out)
        self.assertEqual(cc.FAILED, ["component A"])

    def test_target_not_listed(self):
        # the collision check only of the copied ones, the copy continues
        dst = CaseInsensitiveMySQL()

        def fail():
            raise RuntimeError("SELECT denied")
        dst.availableSelections = fail
        self.src.storeSelection("sel", "{}")
        status, out = self.copy(dst)
        self.assertEqual(status, 0, out)
        self.assertIn("selections of the target not listed", out)
        self.assertEqual(dst.records["selections"], {"sel": "{}"})

    def test_case_insensitive_exact(self):
        # the target file of the same name overwritten, the other skipped
        cc.caseInsensitiveDirectory = lambda dst: True
        self.src.storeComponent("abc", "<definition>new</definition>")
        self.src.storeComponent("ABC", "<definition>2</definition>")
        self.dst.storeComponent("abc", "<definition>old</definition>")
        status, out = self.copy(self.dst)
        self.assertEqual(status, 1, out)
        self.assertEqual(cc.FAILED, ["component ABC"])
        self.assertEqual(self.dst.components(["abc"]),
                         ["<definition>new</definition>"])

    def test_case_sensitive_directory(self):
        # a stray COMPONENTS of a case-sensitive filesystem
        os.mkdir(os.path.join(self.dirs[1], "COMPONENTS"))
        self.assertFalse(self.orig(self.dst))

    def test_mysql_mandatory_flag(self):
        # the same XML, the flag of ABC cleared by abc
        dst = CaseInsensitiveMySQL(
            {"components": {"ABC": "<definition/>"},
             "datasources": {}, "selections": {}})
        dst.flags.add("ABC")
        self.src.storeComponent("abc", "<definition/>")
        status, out = self.copy(dst)
        self.assertEqual(status, 1, out)
        self.assertIn("mandatory flag of component ABC changed", out)
        self.assertEqual(cc.FAILED, ["mandatory flag of ABC"])

    def test_dry_run(self):
        self.src.storeComponent("Det", "<definition>1</definition>")
        self.src.storeComponent("det", "<definition>2</definition>")
        self.src.storeComponent("cp", "<definition>3</definition>")
        self.src.storeComponent("cp ", "<definition>4</definition>")
        status, out = self.copy(None)
        self.assertEqual(status, 0, out)
        self.assertIn("WARNING: components Det, det: the same names for a "
                      "MySQL database", out)
        self.assertIn("WARNING: components Det, det: the same names for a "
                      "directory", out)
        # trailing spaces only for MySQL
        self.assertIn("WARNING: components cp, cp : the same names for a "
                      "MySQL database", out)
        self.assertNotIn("components cp, cp : the same names for a "
                         "directory", out)

    def test_revision_error(self):
        # all copied: only a warning
        self.src.storeComponent("cp1", "<definition/>")
        self.dst.version = lambda: 1 / 0
        status, out = self.copy(self.dst)
        self.assertEqual(status, 0, out)
        self.assertIn("target revision not read", out)

    def test_database(self):
        self.assertIsInstance(
            cc.database('{"directory": "%s"}' % self.dirs[1]), FileDataBase)
        self.assertRaisesRegex(ValueError, "no directory",
                               cc.database, '{"directory": ""}')


if __name__ == '__main__':
    unittest.main()
