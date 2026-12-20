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
ones are kept; -n only lists the records.
"""

import argparse
import json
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
    dst = None if options.dry_run else database(options.target)
    names = [nm for nm in src.availableComponents()
             if options.internal or not src.isInternal(nm)]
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
    for nm, xml in zip(dsnames, src.dataSources(dsnames)):
        dst.storeDataSource(nm, xml)
    for nm, xml in zip(names, src.components(names)):
        dst.storeComponent(nm, xml)
        if nm in mandatory:
            dst.setMandatory(nm)
        else:
            dst.unsetMandatory(nm)
    for nm, sel in zip(selnames, src.selections(selnames)):
        dst.storeSelection(nm, sel)
    print("copied, target revision: %s" % dst.version())
    src.close()
    dst.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
