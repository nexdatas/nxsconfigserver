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
# unittests of the batched database queries, without a database
#
import re
import unittest

import nxsconfigserver.MYSQLDataBase as dbmodule
from nxsconfigserver.MYSQLDataBase import MYSQLDataBase
from nxsconfigserver.XMLConfigurator import XMLConfigurator
from nxsconfigserver.Errors import NonregisteredDBRecordError


class FakeTableConnection(object):
    """ connection with the tables components and datasources, whose
    names are compared case-insensitively as by a MySQL collation """

    def __init__(self, tables):
        self.tables = tables
        self.open = True
        self.queries = []

    def ping(self, *args, **kwargs):
        pass

    def close(self):
        self.open = False

    def cursor(self):
        conn = self

        class Cursor(object):
            rows = []

            def execute(self, query, params=()):
                # the names only as parameters
                conn.queries.append((query, list(params)))
                table = re.search(r"from (\w+) where", query).group(1)
                rows = conn.tables[table]
                names = [nm.lower() for nm in params]
                if " in (" in query:
                    self.assertin(query, len(names))
                    self.rows = [(nm, xml) for nm, xml in rows.items()
                                 if nm.lower() in names]
                else:
                    assert query.endswith("where name = %s;"), query
                    self.rows = [(xml,) for nm, xml in rows.items()
                                 if nm.lower() == names[0]]

            @staticmethod
            def assertin(query, number):
                assert query.endswith(
                    "where name in (%s);" % ", ".join(["%s"] * number)), \
                    query

            def fetchall(self):
                return list(self.rows)

            def fetchone(self):
                return self.rows[0] if self.rows else None

            def close(self):
                pass
        return Cursor()


class MYSQLDataBaseBatchTest(unittest.TestCase):
    """ components and datasources fetched with a query for many names """

    def setUp(self):
        self.orig_connect = dbmodule.MySQLdb.connect
        self.tables = {
            "components": {"cp%d" % i: "<definition>%d</definition>" % i
                           for i in range(7)},
            "datasources": {"ds%d" % i: "<datasource>%d</datasource>" % i
                            for i in range(7)},
        }
        self.tables["datasources"]["Mixed"] = "<datasource>m</datasource>"
        self.conn = FakeTableConnection(self.tables)
        dbmodule.MySQLdb.connect = lambda **args: self.conn
        self.db = MYSQLDataBase()
        self.db.connect({"database": "nxsconfig"})

    def tearDown(self):
        dbmodule.MySQLdb.connect = self.orig_connect

    def test_chunks(self):
        self.db.CHUNK = 3
        names = ["cp%d" % i for i in [5, 0, 3, 1, 6, 2, 4]]
        self.assertEqual(
            self.db.components(names),
            ["<definition>%s</definition>" % nm[2:] for nm in names])
        # 3 + 3 names in queries, the last one alone
        self.assertEqual(
            [" in (" in q for q, _ in self.conn.queries],
            [True, True, False])

    def test_order_and_duplicates(self):
        self.assertEqual(
            self.db.dataSources(["ds2", "ds1", "ds2"]),
            ["<datasource>2</datasource>", "<datasource>1</datasource>",
             "<datasource>2</datasource>"])
        self.assertEqual(len(self.conn.queries), 1)

    def test_case_fallback(self):
        # returned as Mixed, asked as mixed: fetched alone as before
        self.assertEqual(
            self.db.dataSources(["ds1", "mixed"]),
            ["<datasource>1</datasource>", "<datasource>m</datasource>"])
        self.assertEqual(
            [" in (" in q for q, _ in self.conn.queries], [True, False])
        # both spellings asked: the other one alone
        self.conn.queries = []
        self.assertEqual(
            self.db.dataSources(["Mixed", "mixed"]),
            ["<datasource>m</datasource>", "<datasource>m</datasource>"])
        self.assertEqual(
            [p for _, p in self.conn.queries], [["Mixed", "mixed"], ["mixed"]])

    def test_quotes(self):
        self.tables["datasources"]["it's"] = "<datasource>q</datasource>"
        self.assertEqual(
            self.db.dataSources(["ds1", "it's"]),
            ["<datasource>1</datasource>", "<datasource>q</datasource>"])
        self.assertEqual(self.db.dataSources(["it's"]),
                         ["<datasource>q</datasource>"])

    def test_missing_queries(self):
        # a missing one is known from the query of many, not fetched alone
        self.assertEqual(
            self.db.existingDataSources(["ds1", "no1", "no2"]),
            {"ds1": "<datasource>1</datasource>"})
        self.assertEqual(len(self.conn.queries), 1)

    def test_missing(self):
        with self.assertRaisesRegex(
                NonregisteredDBRecordError,
                "DataSource nothere not registered in the database"):
            self.db.dataSources(["ds1", "nothere", "ds2"])
        with self.assertRaisesRegex(
                NonregisteredDBRecordError,
                "Component nothere not registered in the database"):
            self.db.components(["nothere"])

    def test_missing_repeated(self):
        # Ds1 returns ds1, so nope is fetched alone, but only once
        self.assertEqual(
            self.db.existingDataSources(["Ds1", "nope", "nope", "nope"]),
            {"Ds1": "<datasource>1</datasource>"})
        self.assertEqual([p for _, p in self.conn.queries],
                         [["Ds1", "nope"], ["Ds1"], ["nope"]])

    def test_existing(self):
        self.assertEqual(
            self.db.existingDataSources(["ds1", "nothere", "ds3", "ds1"]),
            {"ds1": "<datasource>1</datasource>",
             "ds3": "<datasource>3</datasource>"})

    def test_closed(self):
        db = MYSQLDataBase()
        self.assertEqual(db.components(["cp1"]), [])
        self.assertEqual(db.existingDataSources(["ds1"]), {})


class FakeDeleteConnection(object):
    """ connection for deletions of missing records """

    def __init__(self, args):
        self.args = args
        self.open = True
        self.queries = []
        self.commits = 0
        self.rollbacks = 0

    def ping(self, *args, **kwargs):
        pass

    def close(self):
        self.open = False

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1

    def cursor(self):
        conn = self

        class Cursor(object):

            def execute(self, query, params=()):
                conn.queries.append(query)

            def fetchone(self):
                # select exists(...): missing
                return (0,)

            def close(self):
                pass
        return Cursor()


class MYSQLDataBaseDeleteTest(unittest.TestCase):
    """ deletions of missing records without a revision change """

    def setUp(self):
        self.orig_connect = dbmodule.MySQLdb.connect
        self.conns = []

        def connect(**args):
            if args.get("database") == "typo":
                raise RuntimeError("Unknown database 'typo'")
            self.conns.append(FakeDeleteConnection(args))
            return self.conns[-1]
        dbmodule.MySQLdb.connect = connect

    def tearDown(self):
        dbmodule.MySQLdb.connect = self.orig_connect

    def test_delete_missing(self):
        db = MYSQLDataBase()
        db.connect({"database": "nxsconfig"})
        db.deleteComponent("nothere")
        db.deleteDataSource("nothere")
        conn = self.conns[-1]
        self.assertEqual(conn.commits, 0)
        self.assertEqual(conn.rollbacks, 2)
        self.assertFalse([q for q in conn.queries
                          if "revision" in q or "delete" in q])

    def test_directory_argument(self):
        # an empty directory of a template not passed to MySQLdb
        db = MYSQLDataBase()
        db.connect({"database": "nxsconfig", "directory": None})
        self.assertEqual(self.conns[-1].args, {"database": "nxsconfig"})

    def test_failed_open(self):
        # not reconnected to the previous database, changes are errors
        conf = XMLConfigurator()
        conf.jsonsettings = '{"database": "nxsconfig", "directory": null}'
        conf.open()
        self.assertEqual(self.conns[-1].args, {"database": "nxsconfig"})
        conf.jsonsettings = '{"database": "typo"}'
        self.assertRaises(RuntimeError, conf.open)
        conf.xmlstring = "<definition/>"
        self.assertRaisesRegex(NonregisteredDBRecordError,
                               "No database connected",
                               conf.storeComponent, "cp1")
        self.assertEqual(len(self.conns), 1)
        self.assertFalse(self.conns[0].open)
        # also the reads are errors, not empty
        self.assertRaises(NonregisteredDBRecordError,
                          conf.components, ["cp1"])
        self.assertRaises(NonregisteredDBRecordError,
                          conf.availableComponents)
        self.assertRaises(NonregisteredDBRecordError,
                          conf.createConfiguration, ["cp1"])
        self.assertTrue(conf.version.endswith("<DB_NOT_CONNECTED>"),
                        conf.version)
        # and again
        conf.jsonsettings = '{"database": "nxsconfig"}'
        conf.open()
        self.assertTrue(self.conns[-1].open)

    def test_same_database_down(self):
        # the MySQL database kept, reconnected by the ping of a request,
        # also of settings differing only by an empty directory
        conf = XMLConfigurator()
        conf.jsonsettings = '{"database": "nxsconfig", "directory": null}'
        conf.open()
        conf.jsonsettings = '{"database": "nxsconfig"}'
        down = [True]
        orig = dbmodule.MySQLdb.connect

        def connect(**args):
            if down[0]:
                raise RuntimeError("Can't connect to MySQL server")
            return orig(**args)
        dbmodule.MySQLdb.connect = connect

        def gone(*args, **kwargs):
            raise RuntimeError("MySQL server has gone away")
        self.conns[-1].ping = gone
        self.assertRaises(RuntimeError, conf.open)
        down[0] = False
        conf.deleteComponent("nothere")
        self.assertEqual(len(self.conns), 2)
        self.assertEqual(self.conns[-1].rollbacks, 1)


class FakeDB(object):
    """ database of XMLConfigurator """

    def __init__(self, comps):
        self.comps = comps
        self.calls = []

    def components(self, names):
        self.calls.append(list(names))
        missing = [nm for nm in names if nm not in self.comps]
        if missing:
            raise NonregisteredDBRecordError(
                "Component %s not registered in the database" % missing[0])
        return [self.comps[nm] for nm in names]


class FakeDSDB(object):
    """ database of XMLConfigurator with datasources """

    def __init__(self, error=None):
        self.calls = []
        self.error = error

    def availableDataSources(self):
        return ["mot01", "mot02"]

    def dataSources(self, names):
        self.calls.append(("dataSources", list(names)))
        return ['<datasource name="%s" type="TANGO"><device name="a/b/c"/>'
                '<record name="Position"/></datasource>' % nm
                for nm in names]

    def existingDataSources(self, names):
        self.calls.append(("existingDataSources", list(names)))
        if self.error:
            raise self.error
        return dict(zip(names, self.dataSources(names)))


class AttachDataSourcesTest(unittest.TestCase):
    """ datasources of a component fetched at once """

    def attach(self, db, component):
        conf = XMLConfigurator()
        conf._XMLConfigurator__mydb = db
        return conf._XMLConfigurator__attachDataSources(component)

    def test_one_used_many_times(self):
        db = FakeDSDB()
        comp = "<definition>%s</definition>" % "".join(
            "<field name='f%d'>$datasources.mot01</field>" % i
            for i in range(20))
        res = self.attach(db, comp)
        self.assertEqual(res.count('<datasource name="mot01"'), 20)
        self.assertEqual(db.calls, [("existingDataSources", ["mot01"]),
                                    ("dataSources", ["mot01"])])

    def test_database_error(self):
        # not swallowed, e.g. a lost connection
        db = FakeDSDB(error=RuntimeError("MySQL server has gone away"))
        self.assertRaises(
            RuntimeError, self.attach, db,
            "<definition>$datasources.mot01 $datasources.mot02"
            "</definition>")


class DependentComponentsTest(unittest.TestCase):
    """ dependent components fetched level by level """

    def setUp(self):
        self.comps = {
            "a": "<definition>$components.b $components.c</definition>",
            "b": "<definition>$components.d</definition>",
            "c": "<definition>$components.d</definition>",
            "d": "<definition/>",
        }
        self.conf = XMLConfigurator()
        self.db = FakeDB(self.comps)
        self.conf._XMLConfigurator__mydb = self.db

    def test_order_and_queries(self):
        # the order of the depth-first search, a query for each level
        self.assertEqual(self.conf.dependentComponents(["a"]),
                         ["a", "b", "d", "c"])
        self.assertEqual(self.db.calls, [["a"], ["b", "c"], ["d"]])

    def test_deps_filled(self):
        deps = {}
        self.conf.dependentComponents(["b"], deps)
        self.assertEqual(deps, {"b": ["d"], "d": []})

    def test_deps_not_fetched(self):
        # the ones in deps are not fetched, e.g. not in the database now
        del self.comps["d"]
        self.assertEqual(
            self.conf.dependentComponents(["b"], {"d": []}), ["d", "b"])
        self.assertEqual(self.db.calls, [["b"]])

    def test_missing(self):
        del self.comps["c"]
        self.assertRaises(NonregisteredDBRecordError,
                          self.conf.dependentComponents, ["a"])

    def test_closed(self):
        conf = XMLConfigurator()
        self.assertEqual(conf.dependentComponents(["a"]), ["a"])


if __name__ == '__main__':
    unittest.main()
