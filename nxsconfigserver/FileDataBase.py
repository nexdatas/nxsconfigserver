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

""" Provides the access to a configuration directory with NDTS
configuration files, i.e. the filesystem mode without MySQL

The directory has the layout::

    <directory>/components/<name>.xml
    <directory>/datasources/<name>.ds.xml
    <directory>/selections/<name>.json
    <directory>/mandatory.json      # list of the mandatory components
    <directory>/revision            # configuration revision, e.g. 0

The names are percent-encoded in the file names apart from letters, digits
and ``_-.~``, e.g. ``a/b`` as ``a%2Fb``, and a leading ``.`` as ``%2E``.
The files are written atomically, i.e. into a temporary file renamed to
the file, and the changes are serialized by a lock of
``<directory>/.lock``, so that a server and tools can use the directory
at the same time. The directory has to be on a local, case-sensitive
filesystem: the locks of network filesystems are not reliable, and names
differing only in the letter case would use the same file.

Files changed outside the server, e.g. by git or copied files of
nxscreate, do not change the revision, so that the clients which cache by
the configuration version do not see them: increase the number in
``<directory>/revision`` then as well. The names of such files have to be
encoded as above, e.g. ``my%20comp.xml``; other ones are skipped.
"""

import errno
import json
import os
import tempfile
from contextlib import contextmanager
from urllib.parse import quote, unquote

try:
    import fcntl
except ImportError:  # pragma: no cover
    fcntl = None

from .Errors import NonregisteredDBRecordError
from .MYSQLDataBase import INTERNAL_PREFIXES


def _umask():
    """ the umask of the process, from /proc/self/status on Linux, i.e.
    without changing it, otherwise 022

    :returns: umask
    :rtype: :obj:`int`
    """
    try:
        with open("/proc/self/status") as fl:
            for line in fl:
                if line.startswith("Umask:"):
                    return int(line.split()[1], 8)
    except (OSError, ValueError):
        pass
    return 0o22


#: (:obj:`int`) maximal length of the encoded names in the file names
MAXNAME = 200

#: (:obj:`dict` <:obj:`str`, (:obj:`str`, :obj:`str`)>) \
#:    record kinds: subdirectory and file suffix
KINDS = {
    "components": ("components", ".xml"),
    "datasources": ("datasources", ".ds.xml"),
    "selections": ("selections", ".json"),
}


class FileDataBase(object):

    """ configuration directory with the interface of MYSQLDataBase
    """

    def __init__(self, streams=None):
        """ constructor

        :brief: It creates the FileDataBase instance
        :param streams: tango-like steamset class
        :type streams: :class:`StreamSet` or :class:`tango.LatestDeviceImpl`
        """
        #: (:obj:`str`) configuration directory
        self.__dir = None
        #: (:obj:`set` <:obj:`str`>) skipped files, reported once
        self.__warned = set()
        #: (:class:`StreamSet` or :class:`tango.LatestDeviceImpl`) stream set
        self._streams = streams

    @classmethod
    def isInternal(cls, name):
        """ checks if the component is an internal component

        Internal components are ``__dynamic_component__`` (with optional
        ``x`` suffixes) stored for every scan and ``__configuration_*``
        caches of writer configurations. Storing or deleting them
        does not change the configuration revision.

        :param name: component name
        :type name: :obj:`str`
        :returns: if the component is internal
        :rtype: :obj:`bool`
        """
        return bool(name) and str(name).startswith(INTERNAL_PREFIXES)

    @classmethod
    def isSelected(cls, args):
        """ if the connect arguments select a configuration directory, i.e.
        with a directory or only with an empty one, which is an error of
        connect, but not with MySQL arguments and an empty directory

        :param args: connect arguments, i.e. JSONSettings
        :type args: :obj:`dict` <:obj:`str`, any>
        :returns: if FileDataBase is selected
        :rtype: :obj:`bool`
        """
        if not isinstance(args, dict) or "directory" not in args:
            return False
        return bool(args["directory"]) or len(args) == 1

    @property
    def directory(self):
        """ the configuration directory or None if not connected

        :returns: configuration directory
        :rtype: :obj:`str`
        """
        return self.__dir

    def connect(self, args):
        """ opens the configuration directory, which is created with its
        subdirectories and the revision 0 if they do not exist

        :param args: arguments with the ``directory``
        :type args: :obj:`dict` <:obj:`str`, any>
        """
        if self._streams:
            self._streams.debug(
                "FileDataBase::connect() - connect: %s" % args)
        directory = args.get("directory") if args else None
        if not directory:
            raise ValueError("FileDataBase: no directory in %s" % args)
        directory = os.path.abspath(os.path.expanduser(str(directory)))
        for sub, _ in KINDS.values():
            os.makedirs(os.path.join(directory, sub), exist_ok=True)
        if not os.path.exists(os.path.join(directory, "revision")):
            olddir = self.__dir
            self.__dir = directory
            try:
                with self.__lock():
                    if not os.path.exists(self.__path("revision")):
                        self.__write(self.__path("revision"), "0")
            except Exception:
                self.__dir = olddir
                raise
        # also a read-only directory, e.g. of another user
        self.__dir = directory

    def close(self):
        """ closes the configuration directory, which is used again by the
        next requests as the database connection of MYSQLDataBase
        """

    def __connected(self):
        """ raises an error for changes without a connected directory,
        e.g. after a failed connect
        """
        if self.__dir is None:
            raise NonregisteredDBRecordError(
                "FileDataBase: no configuration directory connected")

    def __path(self, *parts):
        """ the path in the configuration directory

        :param parts: path parts
        :type parts: :obj:`list` <:obj:`str`>
        :returns: path
        :rtype: :obj:`str`
        """
        return os.path.join(self.__dir, *parts)

    @classmethod
    def encode(cls, name):
        """ the file name part of a record name

        :param name: record name
        :type name: :obj:`str`
        :returns: file name part
        :rtype: :obj:`str`
        """
        name = str(name)
        if not name:
            raise NonregisteredDBRecordError("Empty name")
        encoded = quote(name, safe="")
        if encoded.startswith("."):
            encoded = "%2E" + encoded[1:]
        if len(encoded) > MAXNAME:
            raise NonregisteredDBRecordError(
                "Name too long for a file name: %s" % name)
        return encoded

    @classmethod
    def decode(cls, fname):
        """ the record name of a file name part

        :param fname: file name part
        :type fname: :obj:`str`
        :returns: record name
        :rtype: :obj:`str`
        """
        return unquote(fname)

    def __file(self, kind, name):
        """ the file of the record

        :param kind: record kind, i.e. components, datasources or selections
        :type kind: :obj:`str`
        :param name: record name
        :type name: :obj:`str`
        :returns: file path
        :rtype: :obj:`str`
        """
        sub, suffix = KINDS[kind]
        return self.__path(sub, self.encode(name) + suffix)

    @classmethod
    def __read(cls, path):
        """ the content of the file or None if it does not exist

        :param path: file path
        :type path: :obj:`str`
        :returns: file content
        :rtype: :obj:`str`
        """
        try:
            with open(path, encoding="utf-8", newline="") as fl:
                return fl.read()
        except (FileNotFoundError, NotADirectoryError, IsADirectoryError):
            return None

    @classmethod
    def __write(cls, path, text):
        """ writes the file atomically: a temporary file renamed to it

        :param path: file path
        :type path: :obj:`str`
        :param text: file content
        :type text: :obj:`str`
        """
        dirname = os.path.dirname(path)
        fd, tmp = tempfile.mkstemp(dir=dirname, prefix=".tmp.")
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="") as fl:
                fl.write(text)
                fl.flush()
                os.fsync(fl.fileno())
            try:
                # e.g. group-writable files of a shared directory
                os.chmod(tmp, os.stat(path).st_mode & 0o7777)
            except FileNotFoundError:
                os.chmod(tmp, 0o666 & ~_umask())
            os.replace(tmp, path)
        except Exception:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    @classmethod
    def __remove(cls, path):
        """ removes the file

        :param path: file path
        :type path: :obj:`str`
        :returns: if the file existed
        :rtype: :obj:`bool`
        """
        try:
            os.unlink(path)
            return True
        except OSError as e:
            if e.errno == errno.ENOENT:
                return False
            raise

    @contextmanager
    def __lock(self):
        """ the lock of the changes of the directory
        """
        if fcntl is None:  # pragma: no cover
            yield
            return
        path = self.__path(".lock")
        try:
            # flock works also on a read-only descriptor, e.g. of a file
            # of another user
            fd = os.open(path, os.O_RDONLY | os.O_CREAT, 0o666 & ~_umask())
            try:
                # readable by the users of the revision file, e.g. of a
                # group, also with umask 077 of the server
                mode = os.stat(self.__path("revision")).st_mode & 0o444
                if os.fstat(fd).st_mode & 0o444 != mode:
                    os.fchmod(fd, (os.fstat(fd).st_mode & 0o7777) | mode)
            except OSError:
                pass
        except OSError:
            fd = os.open(path, os.O_RDONLY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)

    def __revision(self):
        """ the revision number, checked before any change, within the lock

        :returns: revision number
        :rtype: :obj:`int`
        """
        rev = (self.__read(self.__path("revision")) or "0").strip()
        try:
            return int(rev or 0)
        except ValueError:
            raise NonregisteredDBRecordError(
                "Wrong revision %r in %s, nothing changed"
                % (rev, self.__path("revision")))

    def __incRevision(self, rev):
        """ increases revision number, within the lock

        :param rev: the revision number read by __revision before the change
        :type rev: :obj:`int`
        """
        self.__write(self.__path("revision"), str(rev + 1))

    def version(self):
        """ provides DB configuration version

        :returns: DB configuration version
        :rtype: :obj:`str`
        """
        if self.__dir is None:
            return None
        rev = self.__read(self.__path("revision"))
        if not rev or not rev.strip():
            raise NonregisteredDBRecordError(
                "Revision not registered in %s" % self.__dir)
        return rev.strip()

    def __records(self, kind, names, label, existing=False):
        """ fetches the given records

        :param kind: record kind, i.e. components, datasources or selections
        :type kind: :obj:`str`
        :param names: list of record names
        :type names: :obj:`list` <:obj:`str`>
        :param label: record label of the error message
        :type label: :obj:`str`
        :param existing: a dictionary of the existing records, without
                         errors of the missing ones
        :type existing: :obj:`bool`
        :returns: list of the records, in the order of names, or with
                  existing the dictionary of the existing ones: name, xml
        :rtype: :obj:`list` <:obj:`str`> or
                :obj:`dict` <:obj:`str`, :obj:`str`>
        """
        argout = []
        found = {}
        if self.__dir is not None:
            for ar in names:
                if ar not in found:
                    try:
                        found[ar] = self.__read(self.__file(kind, ar)) \
                            if ar else None
                    except NonregisteredDBRecordError:
                        # e.g. a too long name: not registered
                        found[ar] = None
                if not found[ar]:
                    if existing:
                        continue
                    raise NonregisteredDBRecordError(
                        "%s %s not registered in the database" % (label, ar))
                argout.append(found[ar])
        if existing:
            return {nm: xml for nm, xml in found.items() if xml}
        return argout

    def components(self, names):
        """ fetches the required components

        :param names: list of component names
        :type names: :obj:`list` <:obj:`str`>
        :returns: list of given components
        :rtype: :obj:`list` <:obj:`str`>
        """
        return self.__records("components", names, "Component")

    def selections(self, names):
        """ fetches the required selections

        :param names: list of selection names
        :type names: :obj:`list` <:obj:`str`>
        :returns: list of given selections
        :rtype: :obj:`list` <:obj:`str`>
        """
        return self.__records("selections", names, "Selection")

    def dataSources(self, names):
        """ fetches the required datasources

        :param names: list of datasource names
        :type names: :obj:`list` <:obj:`str`>
        :returns: list of given datasources
        :rtype: :obj:`list` <:obj:`str`>
        """
        return self.__records("datasources", names, "DataSource")

    def existingDataSources(self, names):
        """ fetches the existing datasources of the given ones

        :param names: list of datasource names
        :type names: :obj:`list` <:obj:`str`>
        :returns: dictionary of the existing datasources: name, xml
        :rtype: :obj:`dict` <:obj:`str`, :obj:`str`>
        """
        return self.__records("datasources", names, "DataSource",
                              existing=True)

    def __available(self, kind):
        """ fetches the names of the available records

        :param kind: record kind, i.e. components, datasources or selections
        :type kind: :obj:`str`
        :returns: list of the available record names, sorted
        :rtype: :obj:`list` <:obj:`str`>
        """
        if self.__dir is None:
            return []
        sub, suffix = KINDS[kind]
        names = []
        try:
            fnames = os.listdir(self.__path(sub))
        except FileNotFoundError:
            return []
        for fname in fnames:
            if fname.startswith(".") or not fname.endswith(suffix) or \
                    not os.path.isfile(self.__path(sub, fname)):
                continue
            name = self.decode(fname[:-len(suffix)])
            try:
                canonical = self.encode(name) == fname[:-len(suffix)]
            except NonregisteredDBRecordError:
                canonical = False
            if not canonical:
                # e.g. "my comp.xml" copied by hand, read as my%20comp.xml
                if self._streams and fname not in self.__warned:
                    self.__warned.add(fname)
                    self._streams.warn(
                        "FileDataBase: %s skipped, the name has to be "
                        "encoded as %s" % (fname, quote(name, safe="")))
                continue
            names.append(name)
        return sorted(names)

    def availableComponents(self):
        """ fetches the names of available components

        :returns: list of available components
        :rtype: :obj:`list` <:obj:`str`>
        """
        return self.__available("components")

    def availableSelections(self):
        """ fetches the names of available selections

        :returns: list of available selections
        :rtype: :obj:`list` <:obj:`str`>
        """
        return self.__available("selections")

    def availableDataSources(self):
        """ fetches the names of available datasources

        :returns: list of available datasources
        :rtype: :obj:`list` <:obj:`str`>
        """
        return self.__available("datasources")

    def __store(self, kind, name, text, revision):
        """ stores the record if it changes

        :param kind: record kind, i.e. components, datasources or selections
        :type kind: :obj:`str`
        :param name: record name
        :type name: :obj:`str`
        :param text: record content
        :type text: :obj:`str`
        :param revision: if a change increases the revision
        :type revision: :obj:`bool`
        """
        self.__connected()
        path = self.__file(kind, name)
        with self.__lock():
            old = self.__read(path)
            if old != text:
                # checked before any change
                rev = self.__revision() if revision else None
                mandatory = self.__mandatory() \
                    if kind == "components" else []
                self.__write(path, text)
                if old is None and name in mandatory:
                    # a new component is not mandatory, e.g. a stale entry
                    # of one removed outside the server
                    self.__setMandatory(
                        [nm for nm in mandatory if nm != name])
                if revision:
                    self.__incRevision(rev)

    def storeComponent(self, name, xml):
        """ stores the given component

        :param name: name of the component to store
        :type name: :obj:`str`
        :param xml: component tree
        :type xml: :obj:`str`
        """
        self.__store("components", name, xml, not self.isInternal(name))
        if self.__dir is not None and self._streams:
            self._streams.info("FileDataBase::storeComponent()"
                               " - store component %s" % name)

    def storeDataSource(self, name, xml):
        """ stores the given datasource

        :param name: name of the datasource to store
        :type name: :obj:`str`
        :param xml: datasource tree
        :type xml: :obj:`str`
        """
        self.__store("datasources", name, xml, True)
        if self.__dir is not None and self._streams:
            self._streams.info("FileDataBase::storeDataSource() "
                               "- store datasource %s" % name)

    def storeSelection(self, name, selection):
        """ stores the given selection

        :param name: name of the selection to store
        :type name: :obj:`str`
        :param selection: selection tree
        :type selection: :obj:`str`
        """
        self.__store("selections", name, selection, False)
        if self.__dir is not None and self._streams:
            self._streams.info("FileDataBase::storeSelection() "
                               "- store selection %s" % name)

    def __mandatory(self):
        """ the mandatory components as stored

        :returns: list of mandatory components
        :rtype: :obj:`list` <:obj:`str`>
        """
        text = self.__read(self.__path("mandatory.json"))
        if not text or not text.strip():
            return []
        try:
            names = json.loads(text)
        except ValueError as e:
            names = e
        if not isinstance(names, list) or \
                not all(isinstance(nm, str) for nm in names):
            raise NonregisteredDBRecordError(
                "Wrong %s, not a JSON list of names (%s), nothing changed"
                % (self.__path("mandatory.json"), names))
        return names

    def __isfile(self, kind, name):
        """ if the record file exists, False for names of no file

        :param kind: record kind, i.e. components, datasources or selections
        :type kind: :obj:`str`
        :param name: record name
        :type name: :obj:`str`
        :returns: if the record file exists
        :rtype: :obj:`bool`
        """
        try:
            return os.path.isfile(self.__file(kind, name))
        except NonregisteredDBRecordError:
            return False

    def __setMandatory(self, names):
        """ stores the mandatory components

        :param names: list of mandatory components
        :type names: :obj:`list` <:obj:`str`>
        """
        # without stale names, e.g. of components removed outside the server,
        # or names of no file, e.g. empty ones of a file edited by hand
        names = [nm for nm in set(names) if self.__isfile("components", nm)]
        self.__write(self.__path("mandatory.json"),
                     json.dumps(sorted(names), indent=1) + "\n")

    def deleteComponent(self, name):
        """ deletes the given component

        :param name: name of the component to delete
        :type name: :obj:`str`
        """
        self.__connected()
        with self.__lock():
            # checked before any change
            mandatory = self.__mandatory()
            rev = None if self.isInternal(name) else self.__revision()
            removed = self.__remove(self.__file("components", name))
            # also a stale name of a component removed outside the server
            if name in mandatory:
                self.__setMandatory([nm for nm in mandatory if nm != name])
            # the records not changed for a missing one
            if removed and rev is not None:
                self.__incRevision(rev)
        if self._streams:
            self._streams.info("FileDataBase::deleteComponent() "
                               "- delete component %s" % name)

    def deleteSelection(self, name):
        """ deletes the given selection

        :param name: name of the selection to delete
        :type name: :obj:`str`
        """
        self.__connected()
        with self.__lock():
            self.__remove(self.__file("selections", name))
        if self._streams:
            self._streams.info("FileDataBase::deleteSelection() "
                               "- delete selection %s" % name)

    def deleteDataSource(self, name):
        """ deletes the given datasource

        :param name: name of the datasource to delete
        :type name: :obj:`str`
        """
        self.__connected()
        with self.__lock():
            rev = self.__revision()
            # nothing changed for a missing one
            if self.__remove(self.__file("datasources", name)):
                self.__incRevision(rev)
        if self._streams:
            self._streams.info("FileDataBase::deleteDataSource() "
                               "- datasource %s" % name)

    def setMandatory(self, name):
        """ sets components as mandatory

        :param name: name of the component
        :type name: :obj:`str`
        """
        self.__connected()
        with self.__lock():
            mandatory = self.__mandatory()
            if self.__read(self.__file("components", name)) is not None \
                    and name not in mandatory:
                rev = self.__revision()
                self.__setMandatory(mandatory + [name])
                self.__incRevision(rev)
        if self._streams:
            self._streams.info(
                "FileDataBase::setMandatory() - component %s" % name)

    def unsetMandatory(self, name):
        """sets components as not mandatory

        :param name: name of the component to delete
        :type name: :obj:`str`
        """
        self.__connected()
        with self.__lock():
            mandatory = self.__mandatory()
            if self.__read(self.__file("components", name)) is not None \
                    and name in mandatory:
                rev = self.__revision()
                self.__setMandatory([nm for nm in mandatory if nm != name])
                self.__incRevision(rev)
        if self._streams:
            self._streams.info("FileDataBase::unsetMandatory() "
                               "- component %s" % name)

    def mandatory(self):
        """ provides mandatory components

        :returns: list of mandatory components
        :rtype: :obj:`list` <:obj:`str`>
        """
        if self.__dir is None:
            return []
        components = set(self.availableComponents())
        return [nm for nm in self.__mandatory() if nm in components]


if __name__ == "__main__":
    pass
