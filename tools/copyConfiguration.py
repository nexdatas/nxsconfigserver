#!/usr/bin/env python3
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
""" copies the NeXus configuration, i.e. the components with their
mandatory flags, the datasources and the selections, between a MySQL
database and a configuration directory, given by JSONSettings strings
of NXSConfigServer, e.g.

  copyConfiguration.py \\
      '{"database": "nxsconfig", "read_default_file": "/etc/my.cnf"}' \\
      '{"directory": "/var/lib/nxsconfigserver"}'

and back. The records of the target are added or overwritten, the other
ones are kept; -n only lists the records. Names which the target does not
distinguish, i.e. differing only in the letter case for a MySQL database
or a directory on a case-insensitive filesystem, are not copied.
"""

import argparse
import json
import os
import sys

from nxsconfigserver.FileDataBase import FileDataBase
from nxsconfigserver.MYSQLDataBase import MYSQLDataBase


def database(settings):
    """ the connected database of the JSONSettings string

    :param settings: JSONSettings string
    :type settings: :obj:`str`
    :returns: database
    :rtype: :class:`MYSQLDataBase` or :class:`FileDataBase`
    """
    args = json.loads(settings)
    db = FileDataBase() if args.get("directory") else MYSQLDataBase()
    db.connect(args)
    return db


def main():
    """ the main function """
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("source", help="JSONSettings of the source")
    parser.add_argument("target", help="JSONSettings of the target")
    parser.add_argument("-n", "--dry-run", action="store_true",
                        help="only list the records")
    parser.add_argument("--internal", action="store_true",
                        help="also the internal components, e.g. "
                        "__dynamic_component__ and __configuration_*")
    options = parser.parse_args()

    src = database(options.source)
    dst = None
    try:
        if not options.dry_run:
            dst = database(options.target)
        return copy(src, dst, options.internal)
    finally:
        src.close()
        if dst is not None:
            dst.close()


#: (:obj:`list` <:obj:`str`>) records not copied
FAILED = []


def store(fun, label, name, *args):
    """ stores the record, a failure is reported and counted

    :param fun: store function
    :type fun: :obj:`instancemethod`
    :param label: record label
    :type label: :obj:`str`
    :param name: record name
    :type name: :obj:`str`
    :param args: other arguments of the store function
    :type args: :obj:`list`
    :returns: if it is stored
    :rtype: :obj:`bool`
    """
    try:
        fun(name, *args)
        return True
    except Exception as e:
        print("WARNING: %s %s not stored: %s" % (label, name, e))
        FAILED.append("%s %s" % (label, name))
        return False


def fetch(fun, names, label):
    """ the records of the names which can be read, the other ones are
    reported and skipped

    :param fun: fetch function of a list of names
    :type fun: :obj:`instancemethod`
    :param names: record names
    :type names: :obj:`list` <:obj:`str`>
    :param label: record label
    :type label: :obj:`str`
    :returns: list of (name, record)
    :rtype: :obj:`list` < (:obj:`str`, :obj:`str`) >
    """
    try:
        return list(zip(names, fun(names)))
    except Exception:
        records = []
        for nm in names:
            try:
                records.append((nm, fun([nm])[0]))
            except Exception as e:
                print("WARNING: %s %s skipped: %s" % (label, nm, e))
                FAILED.append("%s %s" % (label, nm))
        return records


def collisions(names, spaces=True):
    """ the names which the target may not distinguish, i.e. differing
    only in the letter case or, for a MySQL database, trailing spaces

    :param names: record names
    :type names: :obj:`list` <:obj:`str`>
    :param spaces: also trailing spaces
    :type spaces: :obj:`bool`
    :returns: groups of colliding names
    :rtype: :obj:`list` < :obj:`list` <:obj:`str`> >
    """
    groups = {}
    for nm in names:
        key = nm.lower()
        groups.setdefault(key.rstrip() if spaces else key, []).append(nm)
    return [grp for grp in groups.values() if len(grp) > 1]


def caseInsensitive(dst):
    """ if the target may not distinguish the letter case of names, i.e.
    a MySQL database with a case-insensitive collation or a directory on
    a case-insensitive filesystem, e.g. of macOS

    :param dst: target database
    :type dst: :class:`MYSQLDataBase` or :class:`FileDataBase`
    :returns: if the letter case may not be distinguished
    :rtype: :obj:`bool`
    """
    if isinstance(dst, MYSQLDataBase):
        # the tables of nxsconfigserver-db have BINARY, i.e. case-sensitive,
        # names, but not ones created otherwise
        return True
    directory = dst.directory
    return os.path.exists(os.path.join(directory, "COMPONENTS"))


def version(dst):
    """ the revision of the target or the error

    :param dst: target database
    :type dst: :class:`MYSQLDataBase` or :class:`FileDataBase`
    :returns: revision
    :rtype: :obj:`str`
    """
    try:
        return dst.version()
    except Exception as e:
        FAILED.append("revision")
        return "unknown (%s)" % e


def without(names, label, spaces):
    """ the names without the colliding ones, which are reported as not
    copied, i.e. without overwriting each other in the target

    :param names: record names
    :type names: :obj:`list` <:obj:`str`>
    :param label: record label
    :type label: :obj:`str`
    :param spaces: also trailing spaces
    :type spaces: :obj:`bool`
    :returns: names to copy
    :rtype: :obj:`list` <:obj:`str`>
    """
    clash = set()
    for grp in collisions(names, spaces):
        print("WARNING: %ss %s not copied: the same names for the target, "
              "differing only in the letter case%s"
              % (label, ", ".join(grp),
                 " or trailing spaces" if spaces else ""))
        FAILED.extend("%s %s" % (label, nm) for nm in grp)
        clash.update(grp)
    return [nm for nm in names if nm not in clash]


def copy(src, dst, internal=False):
    """ copies the configuration, with dst None only lists it

    :param src: source database
    :type src: :class:`MYSQLDataBase` or :class:`FileDataBase`
    :param dst: target database
    :type dst: :class:`MYSQLDataBase` or :class:`FileDataBase`
    :param internal: also the internal components
    :type internal: :obj:`bool`
    :returns: exit status
    :rtype: :obj:`int`
    """
    names = [nm for nm in src.availableComponents()
             if internal or not src.isInternal(nm)]
    dsnames = src.availableDataSources()
    selnames = src.availableSelections()
    mandatory = set(src.mandatory())
    print("components: %d (mandatory: %d), datasources: %d, "
          "selections: %d" % (len(names), len(mandatory & set(names)),
                              len(dsnames), len(selnames)))
    if dst is None:
        for nm in names:
            print("  component  %s%s" % (
                nm, " (mandatory)" if nm in mandatory else ""))
        for nm in dsnames:
            print("  datasource %s" % nm)
        for nm in selnames:
            print("  selection  %s" % nm)
        return 0
    if caseInsensitive(dst):
        spaces = isinstance(dst, MYSQLDataBase)
        names = without(names, "component", spaces)
        dsnames = without(dsnames, "datasource", spaces)
        selnames = without(selnames, "selection", spaces)
    for nm, xml in fetch(src.dataSources, dsnames, "datasource"):
        store(dst.storeDataSource, "datasource", nm, xml)
    for nm, xml in fetch(src.components, names, "component"):
        if store(dst.storeComponent, "component", nm, xml):
            store(dst.setMandatory if nm in mandatory else dst.unsetMandatory,
                  "mandatory flag of", nm)
    for nm, sel in fetch(src.selections, selnames, "selection"):
        store(dst.storeSelection, "selection", nm, sel)
    revision = version(dst)
    if FAILED:
        print("ERROR: not copied: %s; target revision: %s"
              % (", ".join(FAILED), revision))
        return 1
    print("copied, target revision: %s" % revision)
    return 0


if __name__ == "__main__":
    sys.exit(main())
