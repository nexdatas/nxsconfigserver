#!/usr/bin/env python
#   This file is part of nexdatas - Tango Server for NeXus data writer
#
#    Copyright (C) 2012-2017 DESY, Jan Kotanski <jkotan@mail.desy.de>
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

""" Providesthe access to MYSQL database with NDTS configuration files """


import json


try:
    import MySQLdb
except ImportError:
    try:
        import pymysql as MySQLdb
        MySQLdb.install_as_MySQLdb()
    except ImportError:
        # e.g. only with a configuration directory, i.e. FileDataBase
        MySQLdb = None


from .Errors import NonregisteredDBRecordError


#: (:obj:`tuple` <:obj:`str`>) name prefixes of internal components,
#:     i.e. dynamic components and writer configuration caches
INTERNAL_PREFIXES = ("__dynamic_component__", "__configuration_")


class MYSQLDataBase(object):

    """ XML Configurer
    """

    def __init__(self, streams=None):
        """ constructor

        :brief: It creates the MYSQLDataBase instance
        :param streams: tango-like steamset class
        :type streams: :class:`StreamSet` or :class:`tango.LatestDeviceImpl`
        """
        #: (:class:`MySQLdb.connections.Connection`) db instance
        self.__db = None
        #: (:obj:`dict` <:obj:`str`, any>) connect arguments
        self.__args = None
        #: (:obj:`dict` <:obj:`str`, any>) connect arguments string
        self.__argstr = None
        #: (:class:`StreamSet` or :class:`tango.LatestDeviceImpl`) stream set
        self._streams = streams

    @classmethod
    def connectArgs(cls, args):
        """ the arguments of MySQLdb connect, i.e. without an empty directory
        of FileDataBase, e.g. of a template

        :param args: connect arguments, i.e. JSONSettings
        :type args: :obj:`dict` <:obj:`str`, any>
        :returns: arguments of MySQLdb connect
        :rtype: :obj:`dict` <:obj:`str`, any>
        """
        return {k: v for k, v in (args or {}).items() if k != "directory"}

    def connect(self, args):
        """ connects to the database

        :param args: arguments of the MySQLdb connect method
        :type args: :obj:`dict` <:obj:`str`, any>
        """
        if self._streams:
            self._streams.debug(
                "MYSQLDataBase::connect() - connect: %s" % args)
        if MySQLdb is None:
            raise ImportError(
                "MYSQLDataBase: neither MySQLdb nor pymysql is installed")
        args = self.connectArgs(args)
        argstr = json.dumps(args)
        if self.__argstr == argstr and self.__db.open:
            try:
                self.__db.ping()
            except Exception:
                self.close()
                self.__db = MySQLdb.connect(**args)
        else:
            self.close()
            self.__db = MySQLdb.connect(**args)
            self.__args = args
            self.__argstr = argstr

    def __ping(self):
        """ checks the database connection and reconnects if it is lost

        The ``reconnect`` argument of ``ping`` is deprecated in pymysql,
        so a new connection is created if the ping fails.
        """
        try:
            self.__db.ping()
        except Exception:
            if self.__args is None:
                raise
            if self._streams:
                self._streams.debug(
                    "MYSQLDataBase::__ping() - reconnect")
            self.close()
            self.__db = MySQLdb.connect(**self.__args)

    def close(self):
        """ closes database connection

        :brief: It closes connection to the open database
        """
        if self.__db:
            try:
                if self.__db.open:
                    self.__db.close()
            except Exception:
                pass

    def version(self):
        """ provides DB configuration version

        :returns: DB configuration version
        :rtype: :obj:`str`
        """
        argout = None
        cursor = None
        if self.__db is not None:
            try:
                try:
                    self.__ping()
                except Exception:
                    return argout
                if not self.__db.open:
                    self.connect(self.__args)
                cursor = self.__db.cursor()
                cursor.execute(
                    "select value from properties where name = 'revision';")
                data = cursor.fetchone()
                if not data or not data[0]:
                    raise NonregisteredDBRecordError(
                        "Component %s not registered in the database"
                        % self.__args)
                argout = data[0]
                cursor.close()
            except Exception:
                if cursor:
                    cursor.close()
                raise
        return argout

    @classmethod
    def __escape(cls, string):
        """ adds escape characters to string

        :param string: input string
        :type string: :obj:`str`
        :retruns: string with excape characters
        :rtype: :obj:`str`
        """
        return string.replace("\\", "\\\\").replace("'", "\\\'")

    @classmethod
    def __incRevision(cls, cursor):
        """ increases revision number

        :param cursor: transaction cursor
        :type cursor: :class:`MySQLdb.cursors.Cursor`
        """
        cursor.execute(
            "select value from properties where name = 'revision';")
        data = cursor.fetchone()
        new = str(int(data[0]) + 1)
        cursor.execute(
            "update properties set value = '%s' where name = 'revision';"
            % (cls.__escape(new)))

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
        argout = []
        if self.__db is not None:
            cursor = None
            try:
                self.__ping()
                if not self.__db.open:
                    self.connect(self.__args)
                cursor = self.__db.cursor()
                for ar in names:
                    cursor.execute(
                        "select selection from selections where name = '%s';"
                        % self.__escape(ar))
                    data = cursor.fetchone()
                    if not data or not data[0]:
                        raise NonregisteredDBRecordError(
                            "Selection %s not registered in the database" % ar)
                    argout.append(data[0])
                cursor.close()
            except Exception:
                if cursor:
                    cursor.close()
                raise
        return argout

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

    #: (:obj:`int`) maximal number of names in one query
    CHUNK = 500

    def __records(self, table, names, label, existing=False):
        """ fetches the xml of the given records with a query for many
        names; a name which is not returned as it is, e.g. as the names are
        compared case-insensitively, is fetched alone as before

        :param table: table name, i.e. components or datasources
        :type table: :obj:`str`
        :param names: list of record names
        :type names: :obj:`list` <:obj:`str`>
        :param label: record label of the error message
        :type label: :obj:`str`
        :param existing: a dictionary of the existing records, without
                         errors of the missing ones
        :type existing: :obj:`bool`
        :returns: list of the xml of the records, in the order of names,
                  or with existing the dictionary of the existing ones:
                  name, xml
        :rtype: :obj:`list` <:obj:`str`> or
                :obj:`dict` <:obj:`str`, :obj:`str`>
        """
        argout = []
        found = {}
        if self.__db is not None:
            cursor = None
            try:
                self.__ping()
                if not self.__db.open:
                    self.connect(self.__args)
                cursor = self.__db.cursor()
                unique = list(dict.fromkeys(names))
                # names fetched alone as before, as the query may have
                # returned their records with another spelling, e.g. as
                # the names are compared case-insensitively
                alone = set()
                # the found names as compared by the database, roughly
                keys = set()
                for i in range(0, len(unique), self.CHUNK):
                    chunk = unique[i:i + self.CHUNK]
                    if len(chunk) < 2:
                        alone.update(chunk)
                        continue
                    cursor.execute(
                        "select name, xml from %s where name in (%s);"
                        % (table, ", ".join(["%s"] * len(chunk))), chunk)
                    inchunk = set(chunk)
                    other = False
                    for row in cursor.fetchall():
                        if row and row[0] in inchunk:
                            found[row[0]] = row[1]
                            keys.add(row[0].lower().rstrip())
                        elif row:
                            other = True
                    for nm in chunk:
                        if nm not in found and (
                                other or nm.lower().rstrip() in keys):
                            alone.add(nm)
                tried = set()
                for ar in names:
                    if ar not in found and ar in alone and ar not in tried:
                        # once, also a missing one asked many times
                        tried.add(ar)
                        cursor.execute(
                            "select xml from %s where name = %%s;" % table,
                            (ar,))
                        data = cursor.fetchone()
                        found[ar] = data[0] if data else None
                    if not found.get(ar) and existing:
                        found.pop(ar, None)
                        continue
                    if not found.get(ar):
                        raise NonregisteredDBRecordError(
                            "%s %s not registered in the database"
                            % (label, ar))
                    if not existing:
                        argout.append(found[ar])
                cursor.close()
            except Exception:
                if cursor:
                    cursor.close()
                raise
        return found if existing else argout

    def availableComponents(self):
        """ fetches the names of available components

        :returns: list of available components
        :rtype: :obj:`list` <:obj:`str`>
        """
        argout = []
        if self.__db is not None:
            cursor = None
            try:
                self.__ping()
                cursor = self.__db.cursor()
                cursor.execute("select name from components;")
                data = cursor.fetchall()
                argout = [d[0] for d in data]
                cursor.close()
            except Exception:
                if cursor:
                    cursor.close()
                raise

        return argout

    def availableSelections(self):
        """ fetches the names of available selections

        :returns: list of available selections
        :rtype: :obj:`list` <:obj:`str`>
        """
        argout = []
        if self.__db is not None:
            cursor = None
            try:
                self.__ping()
                cursor = self.__db.cursor()
                cursor.execute("select name from selections;")
                data = cursor.fetchall()
                argout = [d[0] for d in data]
                cursor.close()
            except Exception:
                if cursor:
                    cursor.close()
                raise

        return argout

    def availableDataSources(self):
        """ fetches the names of available datasources

        :returns: list of available datasources
        :rtype: :obj:`list` <:obj:`str`>
        """
        argout = []
        if self.__db is not None:
            cursor = None
            try:
                self.__ping()
                if not self.__db.open:
                    self.connect(self.__args)
                cursor = self.__db.cursor()
                cursor.execute("select name from datasources;")
                data = cursor.fetchall()
                argout = [d[0] for d in data]
                cursor.close()
            except Exception:
                if cursor:
                    cursor.close()
                raise
        return argout

    def storeComponent(self, name, xml):
        """ stores the given component

        :param name: name of the component to store
        :type name: :obj:`str`
        :param xml: component tree
        :type xml: :obj:`str`
        """
        if self.__db is not None:
            cursor = None
            try:
                self.__ping()
                if not self.__db.open:
                    self.connect(self.__args)
                cursor = self.__db.cursor()
                cursor.execute(
                    "select xml from components where name = '%s';"
                    % self.__escape(name))
                data = cursor.fetchone()
                if data and len(data) > 0 and data[0]:
                    if data[0] != xml:
                        cursor.execute(
                            "update components set xml"
                            " = '%s' where name = '%s';"
                            % (self.__escape(xml),
                               self.__escape(name)))
                        if not self.isInternal(name):
                            self.__incRevision(cursor)
                        self.__db.commit()
                    else:
                        self.__db.rollback()
                else:
                    cursor.execute(
                        "insert into components "
                        "values('%s', '%s', 0);"
                        % (self.__escape(name),
                           self.__escape(xml)))
                    if not self.isInternal(name):
                        self.__incRevision(cursor)
                    self.__db.commit()
                cursor.close()
            except Exception:
                self.__db.rollback()
                if cursor:
                    cursor.close()
                raise

            if self._streams:
                self._streams.info("MYSQLDataBase::storeComponent()"
                                   " - store component %s" % name)

    def storeDataSource(self, name, xml):
        """ stores the given datasource

        :param name: name of the datasource to store
        :type name: :obj:`str`
        :param xml: datasource tree
        :type xml: :obj:`str`
        """
        if self.__db is not None:
            cursor = None
            try:
                self.__ping()
                if not self.__db.open:
                    self.connect(self.__args)
                cursor = self.__db.cursor()
                cursor.execute(
                    "select xml from datasources where name = '%s';"
                    % self.__escape(name))
                data = cursor.fetchone()
                if data and len(data) > 0 and data[0]:
                    if data[0] != xml:
                        cursor.execute(
                            "update datasources set "
                            "xml = '%s' where name = '%s';"
                            % (self.__escape(xml),
                               self.__escape(name)))
                        self.__incRevision(cursor)
                        self.__db.commit()
                    else:
                        self.__db.rollback()
                else:
                    cursor.execute(
                        "insert into datasources "
                        "values('%s', '%s');"
                        % (self.__escape(name),
                           self.__escape(xml)))

                    self.__incRevision(cursor)
                    self.__db.commit()
                cursor.close()
            except Exception:
                self.__db.rollback()
                if cursor:
                    cursor.close()
                raise
            if self._streams:
                self._streams.info("MYSQLDataBase::storeDataSource() "
                                   "- store datasource %s" % name)

    def storeSelection(self, name, selection):
        """ stores the given selection

        :param name: name of the selection to store
        :type name: :obj:`str`
        :param selection: selection tree
        :type selection: :obj:`str`
        """
        if self.__db is not None:
            cursor = None
            try:
                self.__ping()
                if not self.__db.open:
                    self.connect(self.__args)
                cursor = self.__db.cursor()
                cursor.execute(
                    "select selection from selections where name = '%s';"
                    % self.__escape(name))
                data = cursor.fetchone()
                if data and len(data) > 0 and data[0]:
                    if data[0] != selection:
                        cursor.execute(
                            "update selections set "
                            "selection = '%s' where name = '%s';"
                            % (self.__escape(selection),
                               self.__escape(name)))
#                        self.__incRevision(cursor)
                        self.__db.commit()
                    else:
                        self.__db.rollback()
                else:
                    cursor.execute(
                        "insert into selections "
                        "values('%s', '%s');"
                        % (self.__escape(name),
                           self.__escape(selection)))

#                    self.__incRevision(cursor)
                    self.__db.commit()
                cursor.close()
            except Exception:
                self.__db.rollback()
                if cursor:
                    cursor.close()
                raise
            if self._streams:
                self._streams.info("MYSQLDataBase::storeSelection() "
                                   "- store selection %s" % name)

    def deleteComponent(self, name):
        """ deletes the given component

        :param name: name of the component to delete
        :type name: :obj:`str`
        """
        if self.__db is not None:
            cursor = None
            try:
                self.__ping()
                if not self.__db.open:
                    self.connect(self.__args)
                cursor = self.__db.cursor()
                cursor.execute(
                    "select exists(select 1 from components where "
                    "name = '%s');" % self.__escape(name))
                data = cursor.fetchone()
                if data[0]:
                    cursor.execute(
                        "delete from components where name = '%s';"
                        % self.__escape(name))
                    # the revision in the same transaction
                    if not self.isInternal(name):
                        self.__incRevision(cursor)
                    self.__db.commit()
                else:
                    # nothing changed for a missing one
                    self.__db.rollback()
                cursor.close()
            except Exception:
                self.__db.rollback()
                if cursor:
                    cursor.close()
                raise

            if self._streams:
                self._streams.info("MYSQLDataBase::deleteComponent() "
                                   "- delete component %s" % name)

    def deleteSelection(self, name):
        """ deletes the given selection

        :param name: name of the selection to delete
        :type name: :obj:`str`
        """
        if self.__db is not None:
            cursor = None
            try:
                self.__ping()
                if not self.__db.open:
                    self.connect(self.__args)
                cursor = self.__db.cursor()
                cursor.execute(
                    "select exists(select 1 from selections where "
                    "name = '%s');" % self.__escape(name))
                data = cursor.fetchone()
                if data[0]:
                    cursor.execute(
                        "delete from selections where name = '%s';"
                        % self.__escape(name))

                    self.__db.commit()
#                self.__incRevision(cursor)
                cursor.close()
            except Exception:
                self.__db.rollback()
                if cursor:
                    cursor.close()
                raise

            if self._streams:
                self._streams.info("MYSQLDataBase::deleteSelection() "
                                   "- delete selection %s" % name)

    def setMandatory(self, name):
        """ sets components as mandatory

        :param name: name of the component
        :type name: :obj:`str`
        """
        if self.__db is not None:
            cursor = None
            try:
                self.__ping()
                if not self.__db.open:
                    self.connect(self.__args)
                cursor = self.__db.cursor()
                cursor.execute(
                    "select mandatory from components where name = '%s';"
                    % self.__escape(name))
                data = cursor.fetchone()
                if data and len(data) > 0 and data[0] != 1:
                    cursor.execute(
                        "update components set mandatory = 1 where "
                        "name = '%s';" % self.__escape(name))
                    self.__incRevision(cursor)
                    self.__db.commit()
                else:
                    self.__db.rollback()
                cursor.close()
            except Exception:
                self.__db.rollback()
                if cursor:
                    cursor.close()
                raise
            if self._streams:
                self._streams.info(
                    "MYSQLDataBase::setMandatory() - component %s" % name)

    def unsetMandatory(self, name):
        """sets components as not mandatory

        :param name: name of the component to delete
        :type name: :obj:`str`
        """
        if self.__db is not None:
            cursor = None
            try:
                self.__ping()
                if not self.__db.open:
                    self.connect(self.__args)
                cursor = self.__db.cursor()
                cursor.execute(
                    "select mandatory from components where name = '%s';"
                    % self.__escape(name))
                data = cursor.fetchone()
                if data and len(data) > 0 and data[0] != 0:
                    cursor.execute(
                        "update components set mandatory = 0 where "
                        "name = '%s';" % self.__escape(name))
                    self.__incRevision(cursor)
                    self.__db.commit()
                else:
                    self.__db.rollback()

                cursor.close()
            except Exception:
                self.__db.rollback()
                if cursor:
                    cursor.close()
                raise

            if self._streams:
                self._streams.info("MYSQLDataBase::unsetMandatory() "
                                   "- component %s" % name)

    def mandatory(self):
        """ provides mandatory components

        :returns: list of mandatory components
        :rtype: :obj:`list` <:obj:`str`>
        """
        argout = []
        if self.__db is not None:
            cursor = None
            try:
                self.__ping()
                if not self.__db.open:
                    self.connect(self.__args)
                cursor = self.__db.cursor()
                cursor.execute(
                    "select name from components where mandatory = 1")
                data = cursor.fetchall()
                argout = [d[0] for d in data]
                cursor.close()
            except Exception:
                if cursor:
                    cursor.close()
                raise

        return argout

    def deleteDataSource(self, name):
        """ deletes the given datasource

        :param name: name of the datasource to delete
        :type name: :obj:`str`
        """
        if self.__db is not None:
            cursor = None
            try:
                self.__ping()
                if not self.__db.open:
                    self.connect(self.__args)
                cursor = self.__db.cursor()
                cursor.execute(
                    "select exists(select 1 from datasources where "
                    "name = '%s');" % self.__escape(name))
                data = cursor.fetchone()
                if data[0]:
                    cursor.execute(
                        "delete from datasources where name = '%s';"
                        % self.__escape(name))
                    # the revision in the same transaction
                    self.__incRevision(cursor)
                    self.__db.commit()
                else:
                    # nothing changed for a missing one
                    self.__db.rollback()
                cursor.close()
            except Exception:
                self.__db.rollback()
                if cursor:
                    cursor.close()
                raise
            if self._streams:
                self._streams.info("MYSQLDataBase::deleteDataSource() "
                                   "- datasource %s" % name)


if __name__ == "__main__":
    pass
