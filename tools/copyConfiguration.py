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
ones are kept; -n only lists the records. Names which a directory on a
case-insensitive filesystem does not distinguish, i.e. differing only in
the letter case, are not copied; records of a MySQL database with a
case-insensitive collation overwritten by such names are reported.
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
    # as selected by NXSConfigServer
    db = FileDataBase() if FileDataBase.isSelected(args) else MYSQLDataBase()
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


def mysqlKey(name):
    """ the name as compared by a case-insensitive MySQL collation, i.e.
    without the letter case and trailing spaces

    :param name: record name
    :type name: :obj:`str`
    :returns: comparison key
    :rtype: :obj:`str`
    """
    return name.lower().rstrip()


def fileKey(name):
    """ the file name of the record name as compared by a case-insensitive
    filesystem, i.e. the percent-encoded name without the letter case

    :param name: record name
    :type name: :obj:`str`
    :returns: comparison key
    :rtype: :obj:`str`
    """
    try:
        return FileDataBase.encode(name).lower()
    except Exception:
        # an error of the store
        return name


def collisions(names, key):
    """ the names which the target may not distinguish

    :param names: record names
    :type names: :obj:`list` <:obj:`str`>
    :param key: comparison key of the target
    :type key: :obj:`function`
    :returns: groups of colliding names
    :rtype: :obj:`list` < :obj:`list` <:obj:`str`> >
    """
    groups = {}
    for nm in names:
        groups.setdefault(key(nm), []).append(nm)
    return [sorted(set(grp)) for grp in groups.values()
            if len(set(grp)) > 1]


def caseInsensitiveDirectory(dst):
    """ if the target directory is on a case-insensitive filesystem,
    e.g. of macOS

    :param dst: target database
    :type dst: :class:`FileDataBase`
    :returns: if the letter case is not distinguished
    :rtype: :obj:`bool`
    """
    lower = os.path.join(dst.directory, "components")
    upper = os.path.join(dst.directory, "COMPONENTS")
    # not a stray COMPONENTS of a case-sensitive one
    return os.path.exists(upper) and os.path.samefile(lower, upper)


def mandatoryOf(dst):
    """ the mandatory components of the target or None for an error

    :param dst: target database
    :type dst: :class:`MYSQLDataBase` or :class:`FileDataBase`
    :returns: mandatory components
    :rtype: :obj:`set` <:obj:`str`>
    """
    try:
        return set(dst.mandatory())
    except Exception as e:
        print("WARNING: mandatory components of the target not read, "
              "their flags not checked: %s" % e)
        return None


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
        print("WARNING: target revision not read: %s" % e)
        return "unknown"


class Kind(object):
    """ the records of a kind in the source and the target """

    def __init__(self, label, names, src, dst, fetchname, storename,
                 availablename):
        """ constructor

        :param label: record label
        :type label: :obj:`str`
        :param names: names of the source records to copy
        :type names: :obj:`list` <:obj:`str`>
        :param src: source database
        :type src: :class:`MYSQLDataBase` or :class:`FileDataBase`
        :param dst: target database
        :type dst: :class:`MYSQLDataBase` or :class:`FileDataBase`
        :param fetchname: name of the fetch method of a list of names
        :type fetchname: :obj:`str`
        :param storename: name of the store method
        :type storename: :obj:`str`
        :param availablename: name of the method of the available names
        :type availablename: :obj:`str`
        """
        self.label = label
        self.names = names
        self.src = src
        self.dst = dst
        self.fetchname = fetchname
        self.storename = storename
        self.availablename = availablename
        #: (:obj:`list` <:obj:`str`>) names to check after the copy
        self.check = []
        #: (:obj:`dict` <:obj:`str`, :obj:`str`>) expected target records
        self.expected = {}
        #: (:obj:`set` <:obj:`str`>) names of the target records
        self.existing = set()
        #: (:obj:`bool`) if the mandatory flags are checked
        self.flagcheck = True

    def groups(self, key):
        """ the groups of names, also of the target, which the target may
        not distinguish

        :param key: comparison key of the target
        :type key: :obj:`function`
        :returns: groups of colliding names
        :rtype: :obj:`list` < :obj:`list` <:obj:`str`> >
        """
        try:
            existing = getattr(self.dst, self.availablename)()
        except Exception as e:
            print("WARNING: %ss of the target not listed, only the copied "
                  "ones checked for names it may not distinguish: %s"
                  % (self.label, e))
            existing = []
        self.existing = set(existing)
        return collisions(self.names + existing, key)

    def skip(self, key):
        """ skips the colliding names, i.e. ones of a target which does not
        distinguish them, without overwriting each other or the ones of the
        target

        :param key: comparison key of the target
        :type key: :obj:`function`
        """
        clash = set()
        for grp in self.groups(key):
            mine = [nm for nm in grp if nm in self.names]
            # the name of the target file overwritten as without a clash
            same = [nm for nm in mine if nm in self.existing]
            if len(same) == 1:
                mine.remove(same[0])
            others = [nm for nm in grp if nm not in mine]
            print("WARNING: %s %s not copied: the same file on the "
                  "case-insensitive filesystem of the target%s"
                  % (self.label, ", ".join(mine),
                     " as %s" % ", ".join(others) if others else ""))
            FAILED.extend("%s %s" % (self.label, nm) for nm in mine)
            clash.update(mine)
        self.names = [nm for nm in self.names if nm not in clash]

    def watch(self, key):
        """ remembers the names, which a target with a case-insensitive
        collation does not distinguish, to be checked after the copy, e.g.
        not for the BINARY names of the tables of nxsconfigserver-db

        :param key: comparison key of the target
        :type key: :obj:`function`
        """
        for grp in self.groups(key):
            self.check.extend(grp)
            others = [nm for nm in grp if nm not in self.names]
            self.expected.update(self.target(others))

    def target(self, names):
        """ the records of the target

        :param names: record names
        :type names: :obj:`list` <:obj:`str`>
        :returns: records
        :rtype: :obj:`dict` <:obj:`str`, :obj:`str`>
        """
        records = {}
        for nm in names:
            try:
                records[nm] = getattr(self.dst, self.fetchname)([nm])[0]
            except Exception:
                pass
        return records

    def copy(self, stored=None):
        """ copies the records

        :param stored: function called for the stored ones
        :type stored: :obj:`function`
        """
        for nm, rec in fetch(getattr(self.src, self.fetchname),
                             self.names, self.label):
            if store(getattr(self.dst, self.storename), self.label,
                     nm, rec):
                # only the stored ones, the other ones are reported
                if nm in self.check:
                    self.expected[nm] = rec
                if stored:
                    stored(nm)

    def verify(self):
        """ reports the records overwritten by ones of names which the
        target does not distinguish
        """
        found = self.target(self.check)
        for nm in self.check:
            if nm in self.expected and \
                    (found.get(nm) or "").strip() != \
                    self.expected[nm].strip():
                print("WARNING: %s %s overwritten in the target: names "
                      "differing only in the letter case or trailing spaces "
                      "are the same in its collation" % (self.label, nm))
                FAILED.append("%s %s" % (self.label, nm))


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
        for label, nms in (("components", names), ("datasources", dsnames),
                           ("selections", selnames)):
            for grp in collisions(nms, mysqlKey):
                print("WARNING: %s %s: the same names for a MySQL database "
                      "with a case-insensitive collation"
                      % (label, ", ".join(grp)))
            for grp in collisions(nms, fileKey):
                print("WARNING: %s %s: the same names for a directory on a "
                      "case-insensitive filesystem" % (label, ", ".join(grp)))
        return 0
    kinds = [
        Kind("datasource", dsnames, src, dst, "dataSources",
             "storeDataSource", "availableDataSources"),
        Kind("component", names, src, dst, "components",
             "storeComponent", "availableComponents"),
        Kind("selection", selnames, src, dst, "selections",
             "storeSelection", "availableSelections"),
    ]
    for kind in kinds:
        if isinstance(dst, MYSQLDataBase):
            kind.watch(mysqlKey)
        elif caseInsensitiveDirectory(dst):
            kind.skip(fileKey)

    comps = kinds[1]
    # expected mandatory flags of the components which the target may not
    # distinguish, i.e. of the target ones and of the stored ones
    flags = {}
    if comps.check:
        before = mandatoryOf(dst)
        if before is not None:
            flags = {nm: nm in before for nm in comps.check
                     if nm not in comps.names}
        else:
            comps.flagcheck = False

    def flag(nm):
        if store(dst.setMandatory if nm in mandatory
                 else dst.unsetMandatory, "mandatory flag of", nm) \
                and nm in comps.check and comps.flagcheck:
            flags[nm] = nm in mandatory

    for kind in kinds:
        kind.copy(flag if kind is comps else None)
    for kind in kinds:
        kind.verify()
    after = mandatoryOf(dst) if flags else None
    if after is not None:
        for nm in sorted(flags):
            if (nm in after) != flags[nm]:
                print("WARNING: mandatory flag of component %s changed in "
                      "the target: names differing only in the letter case "
                      "or trailing spaces are the same in its collation" % nm)
                FAILED.append("mandatory flag of %s" % nm)
    revision = version(dst)
    if FAILED:
        print("ERROR: not copied or overwritten: %s; target revision: %s"
              % (", ".join(FAILED), revision))
        return 1
    print("copied, target revision: %s" % revision)
    return 0


if __name__ == "__main__":
    sys.exit(main())
