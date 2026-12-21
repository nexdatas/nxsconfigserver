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

""" Provides the access to a database with NDTS configuration files """

import json
import re
import weakref
from xml import sax
import xml.etree.ElementTree as et
from lxml.etree import XMLParser
from lxml import etree

from .MYSQLDataBase import MYSQLDataBase as MyDB
from .FileDataBase import FileDataBase
from .ComponentParser import ComponentHandler
from .Merger import Merger
from .Errors import NonregisteredDBRecordError, WrongXMLError, WrongJSONError
from .Release import __version__
from .StreamSet import StreamSet


def _tostr(text):
    """ converts text  to str type

    :param text: text
    :type text: :obj:`bytes` or :obj:`unicode`
    :returns: text in str type
    :rtype: :obj:`str`
    """
    if isinstance(text, str):
        return text
    else:
        return str(text, encoding="utf-8")


def _toxml(node):
    """ provides xml content of the whole node

    :param node: DOM node
    :type node: :class:`xml.dom.Node`
    :returns: xml content string
    :rtype: :obj:`str`
    """
    xml = _tostr(et.tostring(node, encoding='unicode', method='xml'))
    if xml.startswith("<?xml version='1.0' encoding='utf8'?>"):
        xml = str(xml[38:])
    elif xml.startswith("<?xml version='1.0' encoding='utf-8'?>"):
        xml = str(xml[39:])
    return xml


class NotConnectedDataBase(object):
    """ database after a failed open: every request is an error, apart
    from the version, None as of an unconnected MYSQLDataBase
    """

    def version(self):
        """ provides DB configuration version

        :returns: None
        :rtype: :obj:`NoneType`
        """
        return None

    def close(self):
        """ closes database connection
        """

    @classmethod
    def isInternal(cls, name):
        """ checks if the component is an internal component

        :param name: component name
        :type name: :obj:`str`
        :returns: if the component is internal
        :rtype: :obj:`bool`
        """
        return MyDB.isInternal(name)

    def __getattr__(self, name):
        """ the other requests: errors

        :param name: method name
        :type name: :obj:`str`
        :returns: function raising an error
        :rtype: :obj:`function`
        """
        if name.startswith("__"):
            raise AttributeError(name)

        def error(*args, **kwargs):
            raise NonregisteredDBRecordError(
                "No database connected, e.g. after a failed Open")
        return error


class XMLConfigurator(object):

    """ XML Configurator
    """

    def __init__(self, server=None):
        """ constructor

        :param server: NXSConfigServer instance
        :type server: :class:`tango.LatestDeviceImpl`
        :brief: It allows to construct XML configurer object

        """
        #: (:class:`StreamSet` or :class:`tango.LatestDeviceImpl`) stream set
        self._streams = StreamSet(weakref.ref(server) if server else None)
        #: (:obj:`str`) XML config string
        self.xmlstring = ""
        #: (:obj:`str`) Merged coponents in XML string without variables
        self.xmlcache = ""
        #: (:obj:`str`) component selection
        self.selection = "{}"
        #: (:obj:`str`) JSON string with arguments to connect to database
        self.jsonsettings = "{}"
        #: (:obj:`str`) datasources to be switched into STEP mode
        self.__stepdatasources = "[]"
        #: (:obj:`str`) datasources to which links will be added
        self.__linkdatasources = "[]"
        #: (:obj:`str`) datasources to which extra links will be added
        self.__extralinkdatasources = "[]"
        #: (:obj:`str`) datasources to be switched into CanFail mode
        self.__canfaildatasources = "[]"

        #: (:obj:`str`) string with XML variables
        self.variables = "{}"

        #: (:obj:`str`) XML variables
        self.__parameters = {}

        #: (:class:`nxsconfigserver.MYSQLDataBase.MYSQLDataBase` or
        #:    :class:`nxsconfigserver.FileDataBase.FileDataBase`) \
        #:        instance of the database, selected by open()
        self.__mydb = MyDB(streams=self._streams)
        #: (:obj:`dict` <:obj:`str`, any>) arguments of the connected database
        self.__dbargs = None

        #: (:obj:`str`) datasource label
        self.__dsLabel = "datasources"

        #: (:obj:`str`) variable label
        self.__varLabel = "var"

        #: (:obj:`str`) component label
        self.__cpLabel = "components"

        #: (:obj:`str`) template label
        self.__templabel = '__template__'

        #: (:obj:`str`) delimiter
        self.__delimiter = '.'

        #: (:obj:`str`) version label
        self.versionLabel = "XCS"

        #: (:obj:`str`) extra link path
        self.extraLinkPath = "instrument:NXinstrument/collection:NXcollection"

        #: (:class:`tango.LatestDeviceImpl`) Tango server
        self.__server = server

    @classmethod
    def __stringToListJson(cls, string):
        """ converts string to json list

        :param string: with list of item or json list
        :type string: :obj:`str`
        :returns: json list
        :rtype: :obj:`str`
        """
        if not string or string == "Not initialised":
            return "[]"
        try:
            acps = json.loads(string)
            if not isinstance(acps, (list, tuple)):
                raise AssertionError()
            jstring = string
        except (ValueError, AssertionError):
            lst = re.sub("[:,;]", "  ", string).split()
            jstring = json.dumps(lst)
        return jstring

    def __getStepDatSources(self):
        """ get method for dataSourceGroup attribute

        :returns: names of STEP dataSources
        :rtype: :obj:`str`
        """
        try:
            lad = json.loads(self.__stepdatasources)
            assert isinstance(lad, list)
            return self.__stepdatasources
        except Exception:
            return '[]'

    def __setStepDatSources(self, names):
        """ set method for dataSourceGroup attribute

        :param names: of STEP dataSources
        :type names: :obj:`str`
        """
        jnames = self.__stringToListJson(names)
        #: administator data
        self.__stepdatasources = jnames

    #: (:obj:`str`) the json data string
    stepdatasources = property(
        __getStepDatSources,
        __setStepDatSources,
        doc='step datasource list')

    def __getLinkDatSources(self):
        """ get method for dataSourceGroup attribute

        :returns: names of LINK dataSources
        :rtype: :obj:`str`
        """
        try:
            lad = json.loads(self.__linkdatasources)
            assert isinstance(lad, list)
            return self.__linkdatasources
        except Exception:
            return '[]'

    def __setLinkDatSources(self, names):
        """ set method for dataSourceGroup attribute

        :param names: of LINK dataSources
        :type names: :obj:`str`
        """
        jnames = self.__stringToListJson(names)
        #: administator data
        self.__linkdatasources = jnames

    #: (:obj:`str`) the json data string
    linkdatasources = property(
        __getLinkDatSources,
        __setLinkDatSources,
        doc='link datasource list')

    def __getExtraLinkDatSources(self):
        """ get method for dataSourceGroup attribute

        :returns: names of EXTRA LINK dataSources
        :rtype: :obj:`str`
        """
        try:
            lad = json.loads(self.__extralinkdatasources)
            assert isinstance(lad, list)
            return self.__extralinkdatasources
        except Exception:
            return '[]'

    def __setExtraLinkDatSources(self, names):
        """ set method for dataSourceGroup attribute

        :param names: of EXTRA LINK dataSources
        :type names: :obj:`str`
        """
        jnames = self.__stringToListJson(names)
        #: administator data
        self.__extralinkdatasources = jnames

    #: (:obj:`str`) the json data string
    extralinkdatasources = property(
        __getExtraLinkDatSources,
        __setExtraLinkDatSources,
        doc='extra link datasource list')

    def __getCanFailDatSources(self):
        """ get method for dataSourceGroup attribute

        :returns: names of CanFail dataSources
        :rtype: :obj:`str`
        """
        try:
            lad = json.loads(self.__canfaildatasources)
            assert isinstance(lad, list)
            return self.__canfaildatasources
        except Exception:
            return '[]'

    def __setCanFailDatSources(self, names):
        """ set method for dataSourceGroup attribute

        :param names: of CanFail dataSources
        :type names: :obj:`str`
        """
        jnames = self.__stringToListJson(names)
        #: administator data
        self.__canfaildatasources = jnames

    #: (:obj:`str`) the json data string
    canfaildatasources = property(
        __getCanFailDatSources,
        __setCanFailDatSources,
        doc='canfail datasource list')

    def __getVersion(self):
        """ get method for version attribute

        :returns: server and configuration version
        :rtype: :obj:`str`
        """
        version = __version__ + \
            "." + self.versionLabel + "." + (
                self.__mydb.version() or "<DB_NOT_CONNECTED>"
            )
        return version

    #: (:obj:`str`)configuration version
    version = property(__getVersion,
                       doc='configuration version')

    def open(self):
        """ opens database connection

        :brief: It opens connection to the give database by JSON string:
                the MySQL database of MySQLdb connect arguments, e.g.
                {"database": "nxsconfig", "read_default_file": "/etc/my.cnf"},
                or with a "directory", e.g. {"directory":
                "/var/lib/nxsconfigserver"}, the configuration directory
                (FileDataBase), without MySQL
        """
        args = {}
        self._streams.info("XMLConfigurator::open() - Open connection")
        try:
            js = json.loads(self.jsonsettings)
            targs = dict(js.items())
            for k in targs.keys():
                args[str(k)] = targs[k]
        except Exception:
            self._streams.info("%s" % args)
            args = {}
        backend = FileDataBase if FileDataBase.isSelected(args) else MyDB
        # the MySQL connection reused, e.g. for the same arguments
        reuse = isinstance(self.__mydb, backend) and backend is MyDB
        mydb = self.__mydb if reuse else backend(streams=self._streams)
        olddb = None if reuse else self.__mydb
        try:
            mydb.connect(args)
        except Exception:
            if reuse and MyDB.connectArgs(args) == self.__dbargs:
                # the same database, e.g. restarted: reconnected by the ping
                # of the next request
                raise
            # not connected, i.e. not using the previous database any more,
            # also not reconnected by a ping of the previous MySQL arguments
            olddb = self.__mydb
            self.__mydb = NotConnectedDataBase()
            self.__dbargs = None
            raise
        else:
            self.__mydb = mydb
            self.__dbargs = MyDB.connectArgs(args) \
                if backend is MyDB else None
        finally:
            if olddb:
                try:
                    olddb.close()
                except Exception as e:
                    self._streams.warn(
                        "XMLConfigurator::open() - close: %s" % e)

    def close(self):
        """ closes database connection

        :brief: It closes connection to the open database
        """

        if self.__mydb:
            self.__mydb.close()
        self._streams.info("XMLConfigurator::close() - Close connection")

    def components(self, names):
        """ fetches the required components

        :param names: list of component names
        :type names: :obj:`list` <:obj:`str`>
        :returns: list of given components
        :rtype: :obj:`list` <:obj:`str`>
        """
        argout = []
        if self.__mydb:
            argout = self.__mydb.components(names)
        return argout

    def selections(self, names):
        """ fetches the required selections

        :param names: list of selection names
        :type names: :obj:`list` <:obj:`str`>
        :returns: list of given selections
        :rtype: :obj:`list` <:obj:`str`>
        """
        argout = []
        if self.__mydb:
            argout = self.__mydb.selections(names)
        return argout

    def instantiatedComponents(self, names):
        """ instantiates the required components

        :param names: list of component names
        :type names: :obj:`list` <:obj:`str`>
        :returns: list of instantiated components
        :rtype: :obj:`list` <:obj:`str`>
        """
        comps = []
        if self.__mydb:
            comps = self.__mydb.components(names)
            comps = [self.__instantiate(cp) for cp in comps]
        return comps

    def instantiatedDataSources(self, names):
        """ instantiates the required datasources

        :param names: list of datasource names
        :type names: :obj:`list` <:obj:`str`>
        :returns: list of instantiated datasources
        :rtype: :obj:`list` <:obj:`str`>
        """
        comps = []
        if self.__mydb:
            comps = self.__mydb.dataSources(names)
            comps = [self.__dsinstantiate(ds) for ds in comps]
        return comps

    def __instantiate(self, xmlcp):
        """ instantiates the xml component

        :param xmlcp: xml component
        :type xmlcp: :obj:`str`
        :returns: instantiated components
        :rtype: :obj:`str`

        """
        return self.__attachVariables(
            self.__attachDataSources(
                self.__attachVariables(
                    self.__attachComponents(
                        xmlcp))))

    def __dsinstantiate(self, xmlcp):
        """ instantiates the xml datasource

        :param xmlcp: xml datasource
        :type xmlcp: :obj:`str`
        :returns: instantiated datasource
        :rtype: :obj:`str`

        """
        return self.__attachVariables(
            self.__attachDataSources(xmlcp))

    def componentDataSources(self, name):
        """ provides a list of datasources from the given component

        :param name: given component
        :type name: :obj:`str`
        :returns: list of datasource names from the given component
        :rtype: :obj:`list` <:obj:`str`>
        """
        cpl = []
        if self.__mydb:
            cpl = self.instantiatedComponents([name])
            if len(cpl) > 0:
                handler = ComponentHandler(self.__dsLabel)
                text = str(cpl[0]).strip()
                sax.parseString(bytes(text, "utf-8"), handler)
                return list(handler.datasources.keys())
            else:
                return []

    def componentsDataSources(self, names):
        """ provides a list of datasources from the given components

        :param names: given components
        :type names: :obj:`list` <:obj:`str`>
        :returns: list of datasource names from the given components
        :rtype: :obj:`list` <:obj:`str`>
        """
        mcnf = str(self.merge(names)).strip()
        if mcnf:
            cnf = self.__instantiate(mcnf)
            handler = ComponentHandler(self.__dsLabel)
            sax.parseString(bytes(cnf, "UTF-8"), handler)
            return list(handler.datasources.keys())
        else:
            return []

    def __findElements(self, text, label, delimiter=None, rechars=None):
        """ provides a list of elements from the given text

        :param text: give text
        :type text: :obj:`str`
        :param label: element label
        :type label: :obj:`str`
        :param delimiter: element end delimiter
        :param rechars: possible characters of element value
                      as a regular expression string
        :type rechars: :obj:`str`
        :returns: list of element names from the given text
        :rtype: :obj:`list` <:obj:`str`>
        """
        variables = []
        delimiter = delimiter or self.__delimiter
        rechars = rechars or r"[\w]+"
        index = text.find("$%s%s" % (label, delimiter))
        while index != -1:
            try:
                finder = re.finditer(
                    rechars, text[(index + len(label) + 2):]
                )
                subc = finder.__next__().group(0)
            except Exception:
                subc = ""
            name = subc.strip() if subc else ""
            if name:
                variables.append(name)
            index = text.find("$%s%s" % (label, delimiter), index + 1)

        return variables

    def componentVariables(self, name):
        """ provides a list of variables from the given components

        :param name: given component
        :type name: :obj:`str`
        :returns: list of variable names from the given components
        :rtype: :obj:`str`
        """
        cpl = []
        if self.__mydb:
            cpl = self.__mydb.components([name])
            if len(cpl) > 0:
                text = str(cpl[0]).strip()
                return list(self.__findElements(text, self.__varLabel))
            else:
                return []

    def componentsVariables(self, names):
        """ provides a tuple of variables from the given components

        :param names: given components
        :type names: :obj:`list` <:obj:`str`>

        :returns: tuple of variable names from the given components
        :rtype: :obj:`list` <:obj:`str`>
        """
        cnf = str(self.merge(names)).strip()
        if cnf:
            return list(self.__findElements(cnf, self.__varLabel))
        else:
            return []

    def dependentComponents(self, names, deps=None):
        """ provides dependent components

        :param names: component names to check
        :type names: :obj:`list` <:obj:`str`>
        :param deps: dictionery with dependent components
        :type deps: :obj:`dict` <:obj:`str`, :obj:`str`>
        :returns: list of depending components
        :rtype: :obj:`list` <:obj:`str`>
        """
        return self.__dependentComponents(names, deps)[0]

    def __dependentComponents(self, names, deps=None, xmls=None, refs=None):
        """ provides dependent components and their xml

        :param names: component names to check
        :type names: :obj:`list` <:obj:`str`>
        :param deps: dictionery with dependent components
        :type deps: :obj:`dict` <:obj:`str`, :obj:`str`>
        :param xmls: dictionery with xml of the fetched components
        :type xmls: :obj:`dict` <:obj:`str`, :obj:`str`>
        :param refs: dictionery with the components referred by the fetched
                     ones, found once
        :type refs: :obj:`dict` <:obj:`str`, :obj:`list` <:obj:`str`>>
        :returns: list of depending components and the xml of the fetched
                  components
        :rtype: (:obj:`list` <:obj:`str`>,
                 :obj:`dict` <:obj:`str`, :obj:`str`>)
        """
        dps = deps if deps is not None else {}
        if xmls is None:
            # the components fetched level by level, with a query for each
            # level, not for each component, without the ones of deps
            xmls = {}
            refs = {}
            level = list(dict.fromkeys(nm for nm in names if nm not in dps))
            while level:
                fetched = self.__mydb.components(level)
                if len(fetched) != len(level):
                    # e.g. without an open database: as before
                    break
                xmls.update(zip(level, fetched))
                for nm in level:
                    if xmls[nm]:
                        refs[nm] = self.__findElements(
                            xmls[nm], self.__cpLabel)
                level = list(dict.fromkeys(
                    dn for nm in level for dn in refs.get(nm, [])
                    if dn not in xmls and dn not in dps))
        refs = refs if refs is not None else {}
        for nm in names:
            if nm not in dps:
                dps[nm] = []
                if nm in xmls:
                    cpl = [xmls[nm]]
                else:
                    cpl = self.__mydb.components([nm])
                if cpl and cpl[0]:
                    dps[nm] = refs[nm] if nm in refs else \
                        self.__findElements(cpl[0], self.__cpLabel)
                    self.__dependentComponents(dps[nm], dps, xmls, refs)
        return list(dps.keys()), xmls

    def dataSources(self, names, _=None):
        """ fetches the required datasources

        :param names: list of datasource names
        :type names: :obj:`list` <:obj:`str`>
        :returns: list of given datasources
        :rtype: :obj:`list` <:obj:`str`>
        """
        argout = []
        if self.__mydb:
            argout = self.__mydb.dataSources(names)
        return argout

    def availableComponents(self):
        """ fetches the names of available components

        :returns: list of available components
        :rtype: :obj:`list` <:obj:`str`>
        """
        argout = []
        if self.__mydb:
            argout = self.__mydb.availableComponents()
        return argout

    def availableSelections(self):
        """ fetches the names of available selections

        :returns: list of available selections
        :rtype: :obj:`list` <:obj:`str`>
        """
        argout = []
        if self.__mydb:
            argout = self.__mydb.availableSelections()
        return argout

    def availableDataSources(self):
        """ fetches the names of available datasources

        :returns: list of available datasources
        :rtype: :obj:`list` <:obj:`str`>
        """
        argout = []
        if self.__mydb:
            argout = self.__mydb.availableDataSources()
        return argout

    def storeComponent(self, name):
        """ stores the component from the xmlstring attribute

        :param name: name of the component to store
        :type name: :obj:`str`
        """
        if self.__mydb:
            try:
                et.fromstring(
                    bytes(self.xmlstring, "UTF-8"),
                    parser=XMLParser(collect_ids=False))
            except Exception as e:
                raise WrongXMLError("WrongXMLError: %s" % str(e))
            self.__mydb.storeComponent(name, self.xmlstring)

    def storeSelection(self, name):
        """ stores the selection from the xmlstring attribute

        :param name: name of the selection to store
        :type name: :obj:`str`
        """
        if self.__mydb:
            try:
                json.loads(self.selection)
            except Exception as e:
                raise WrongJSONError("WrongJSONError: %s" % str(e))
            self.__mydb.storeSelection(name, self.selection)

    def storeDataSource(self, name):
        """ stores the datasource from the xmlstring attribute

        :param name: name of the datasource to store
        :type name: :obj:`str`
        """
        if self.__mydb:
            try:
                et.fromstring(
                    bytes(self.xmlstring, "UTF-8"),
                    parser=XMLParser(collect_ids=False))
            except Exception as e:
                raise WrongXMLError("WrongXMLError: %s" % str(e))
            self.__mydb.storeDataSource(name, self.xmlstring)

    def deleteComponent(self, name):
        """ deletes the given component

        :param name: name of the component to delete
        :type name: :obj:`str`
        """
        if self.__mydb:
            self.__mydb.deleteComponent(name)

    def deleteSelection(self, name):
        """ deletes the given selection

        :param name: name of the selection to delete
        :type name: :obj:`str`
        """
        if self.__mydb:
            self.__mydb.deleteSelection(name)

    def deleteDataSource(self, name):
        """ deletes the given datasource

        :param name: name of the datasource to delete
        :type name: :obj:`str`
        """
        if self.__mydb:
            self.__mydb.deleteDataSource(name)

    def setComponentDataSources(self, jdict):
        """ sets component datasources according to given dict

        :param jdict: JSON dict of component datasources
        :type jdict: :obj:`str`
        """
        cps = json.loads(jdict)
        avcp = set(self.availableComponents())
        for cpname, dsdict in cps.items():
            if cpname.startswith(self.__templabel):
                tcpname = cpname
                cpname = cpname[len(self.__templabel):]
            else:
                tcpname = self.__templabel + cpname
            if tcpname not in avcp:
                if cpname not in avcp:
                    raise NonregisteredDBRecordError(
                        "The %s %s not registered" % (
                            "component", cpname))
                else:
                    tcomp = self.components([cpname])[0]
                    self.__mydb.storeComponent(tcpname, tcomp)
            else:
                tcomp = self.components([tcpname])[0]
            tcpdss = self.componentDataSources(tcpname)
            self.__parameters = {}
            disds = set()
            for tds, ds in dsdict.items():
                if tds not in tcpdss:
                    raise NonregisteredDBRecordError(
                        "The datasource %s absent in the component %s"
                        % (tds, tcpname))
                elif ds:
                    self.__parameters[str(tds)] = "$datasources.%s" % ds
                else:
                    self.__parameters[str(tds)] = ""
                    disds.add(str(tds))
            if disds:
                tcomp = self.__commentDataSources(tcomp, disds)
            comp = self.__attachElements(
                tcomp, self.__dsLabel,
                list(self.__parameters.keys()),
                self.__getParameter, onlyexisting=True)
            self.__mydb.storeComponent(cpname, comp)

    @classmethod
    def __commentDataSources(cls, comp, disds):
        """ switch diable datasources into POSTRUN mode

        :param comp: xml component
        :type comp: :obj:`str`
        :param disds: list of disable datasources
        :type disds: :obj:`list` <:obj:`str`>
        """
        mgr = Merger()
        mgr.switchdatasources = list(disds) or []
        mgr.modesToSwitch = {
            "INIT": "POSTRUN",
            "FINAL": "POSTRUN",
            "STEP": "POSTRUN"}
        mgr.collect([comp])
        mgr.merge()
        return mgr.toString()

    def setMandatoryComponents(self, names):
        """ sets the mandtaory components

        :param names: list of component names
        :type names: :obj:`list` <:obj:`str`>
        """
        for name in names:
            self.__mydb.setMandatory(name)

    def unsetMandatoryComponents(self, names):
        """ sets the mandatory components

        :param names: list of component names
        :type names: :obj:`list` <:obj:`str`>
        """
        for name in names:
            self.__mydb.unsetMandatory(name)

    def mandatoryComponents(self):
        """ provides names of the mandatory components

        :returns: mandatory components
        :rtype: :obj:`list` <:obj:`str`>
        """
        argout = []
        if self.__mydb:
            argout = self.__mydb.mandatory()
        return argout

    def __getVariable(self, name, default=None):
        """ provides variable value

        :param name: variable name
        :type name: :obj:`str`
        """
        if len(name) > 0 and name[0] and name[0] in self.__parameters:
            return [self.__parameters[name[0]]]
        elif default is not None:
            return [str(default)]
        else:
            return [""]

    def __getParameter(self, name, _=None):
        """ provides parameter value

        :param name: parameter name
        :type name: :obj:`str`
        """
        if len(name) > 0 and name[0] and name[0] in self.__parameters:
            return [self.__parameters[name[0]]]
        else:
            return []

    def __attachElements(self, component, label, keys, funValue,
                         tag=None, onlyexisting=False):
        """ attaches elements to component

        :param component: given component
        :type component: :obj:`str`
        :param label: element label
        :type label: :obj:`str`
        :param keys: element names
        :type label: :obj:`list` <:obj:`str`>
        :param funValue: function of element value
        :type funValue: :obj:`instancemethod`
        :param tag: xml tag
        :type tag: :obj:`str`
        :param onlyexisting: attachElement only if exists
        :type onlyexisting: :obj:`bool`
        :returns: component with attached variables
        :rtype: :obj:`str`
        """
        if tag:
            # the elements fetched together, with a query for all
            keys = set(keys)
            funValue = self.__prefetched(
                funValue, [nm for nm in self.__findElements(
                    component, label, rechars=r"[\w.]+") if nm in keys],
                getattr(self.__mydb, "existingDataSources", None)
                if tag == "datasource" else None)
        dscache = {}
        index = component.find("$%s%s" % (label, self.__delimiter))
        while index != -1:
            defsubc = None
            subc = ''
            dsubc = ''
            try:
                finder = re.finditer(
                    r"[\w.]+",
                    component[(index + len(label) + 2):])
                subc = finder.__next__().group(0)

                if not tag:
                    offset = index + len(subc) + len(label) + 2
                    if component[offset] == '#':
                        if component[offset + 1:offset + 7] == '&quot;':
                            soff = component[(offset + 7):].find('&quot;')
                            dsubc = component[
                                (offset + 1):(offset + 13 + soff)]
                            defsubc = dsubc[6:-6].replace('\\"', '"')
                        elif component[offset + 1:offset + 8] == '\\&quot;':
                            soff = component[(offset + 8):].find('\\&quot;')
                            dsubc = component[
                                (offset + 1):(offset + 15 + soff)]
                            defsubc = dsubc[7:-7].replace('\\"', '"')
                        else:
                            finder = re.finditer(
                                r"([\"'])(?:\\\1|.)*?\1",
                                component[(offset + 1):])
                            dsubc = finder.__next__().group(0)
                            if dsubc:
                                if dsubc[0] == "'":
                                    defsubc = dsubc[1:-1].replace("\\'", "'")
                                elif dsubc[0] == '"':
                                    defsubc = dsubc[1:-1].replace('\\"', '"')
            except Exception:
                pass
            name = subc.strip() if subc else ""
            if name:
                if tag and name not in keys:
                    if not onlyexisting:
                        raise NonregisteredDBRecordError(
                            "The %s %s of %s not registered in the "
                            "DataBase" % (
                                tag if tag else "variable",
                                name, component))
                try:
                    xmlds = funValue([name], defsubc)
                except Exception:
                    xmlds = []
                if not onlyexisting and not xmlds:
                    raise NonregisteredDBRecordError(
                        "The %s %s of %s not registered" % (
                            tag if tag else "variable", name, component))
                if tag and xmlds and name in dscache:
                    ds = dscache[name]
                elif tag and xmlds:
                    root = et.fromstring(
                        bytes(xmlds[0], "UTF-8"),
                        parser=XMLParser(collect_ids=False))
                    if root.tag == tag:
                        etds = [root]
                    else:
                        etds = root.findall(".//%s" % tag)
                    # domds = dom.getElementsByTagName(tag)
                    if not etds:
                        raise NonregisteredDBRecordError(
                            "The %s %s of %s not registered in the DataBase"
                            % (tag if tag else "variable", name, component))
                    ds = _toxml(etds[0])
                    if not ds:
                        raise NonregisteredDBRecordError(
                            "The %s %s of %s not registered" % (
                                tag if tag else "variable", name, component))
                    ds = "\n" + ds
                    dscache[name] = ds
                else:
                    ds = xmlds[0] if (xmlds or not onlyexisting) else None
                if xmlds:
                    component = component[0:index] + ("%s" % ds) \
                        + component[
                            (index + len(subc) + len(label) + 2 +
                             ((len(dsubc) + 1)
                              if defsubc is not None else 0)):]
                if not onlyexisting:
                    index = component.find("$%s%s" % (label, self.__delimiter))
                else:
                    index = component.find(
                        "$%s%s" % (label, self.__delimiter),
                        index + 1)
            else:
                raise NonregisteredDBRecordError(
                    "The %s %s of %s not registered" % (
                        tag if tag else "variable", name, component))
        return component

    @classmethod
    def __prefetched(cls, funValue, names, fetch=None):
        """ provides funValue with the values of the given names fetched at
        once, the other names are fetched by funValue as before

        :param funValue: function of element values: names, default
        :type funValue: :obj:`instancemethod`
        :param names: element names
        :type names: :obj:`list` <:obj:`str`>
        :param fetch: function of a dictionary of the existing values of
                      the names, e.g. existingDataSources of the database;
                      without it nothing is fetched at once
        :type fetch: :obj:`instancemethod`
        :returns: function of element values
        :rtype: :obj:`instancemethod`
        """
        names = list(dict.fromkeys(names))
        values = {}
        if names and fetch is not None:
            try:
                # also one name, e.g. used many times; the missing ones are
                # reported by funValue
                values = fetch(names)
            except NonregisteredDBRecordError:
                values = {}

        def value(nms, default=None):
            if len(nms) == 1 and values.get(nms[0]):
                return [values[nms[0]]]
            return funValue(nms, default)
        return value

    def __attachVariables(self, component, cpvars=None):
        """ attaches variables to component

        :param component: given component
        :type component: :obj:`str`
        :param cpvars: dictionary with component variable values
        :type cpvars: :obj:`dict` <:obj:`str` , :obj:`str`>
        :returns: component with attached variables
        :rtype: :obj:`str`
        """
        if not component:
            return
        self.__parameters = {}
        js = json.loads(self.variables)
        targs = cpvars or {}
        targs.update(dict(js.items()))
        for k in targs.keys():
            self.__parameters[str(k)] = str(targs[k])
        return self.__attachElements(
            component, self.__varLabel,
            list(self.__parameters.keys()), self.__getVariable)

    def __attachComponents(self, component, onlyexisting=False):
        """ attaches variables to component

        :param component: given component
        :param onlyexisting: attachElement only if exists
        :type onlyexisting: :obj:`bool`
        :type component: :obj:`str`
        :returns: component with attached variables
        :rtype: :obj:`str`
        """
        if not component:
            return
        return self.__attachElements(
            component, self.__cpLabel, [], lambda x, y: [""],
            onlyexisting=onlyexisting)

    def __attachDataSources(self, component, onlyexisting=False):
        """ attaches datasources to component

        :param component: given component
        :type component: :obj:`str`
        :param onlyexisting: attachElement only if exists
        :type onlyexisting: :obj:`bool`
        :returns: component with attached datasources
        :rtype: :obj:`str`
        """
        if not component:
            return
        return self.__attachElements(
            component, self.__dsLabel,
            self.availableDataSources(), self.dataSources,
            "datasource", onlyexisting=onlyexisting)

    def merge(self, names):
        """ merges the give components

        :param names: list of component names
        :type names: :obj:`list` <:obj:`str`>
        :return: merged components
        :rtype: :obj:`str`
        """
        return self.__mergeVars(names, False)

    def __variableComponentValues(self, comps):
        """ finds variable values defined in components

        :param comps: list of component xml strings
        :type comps: :obj:`list` <:obj:`str`>
        :returns: dictionary with variable values
        :rtype: :obj:`dict` <:obj:`str` , :obj:`str`>
        """
        cpvars = {}
        for cp in comps:
            varls = self.__findElements(cp, self.__varLabel, "(", r"[=\w]+")
            for var in varls:
                if "=" in var:
                    key, value = var.split("=")
                cpvars[str(key)] = str(value)
        return cpvars

    def __mergeVars(self, names, withVariables=False, onlyCache=False):
        """ merges the give components

        :param names: list of component names
        :type names: :obj:`list` <:obj:`str`>
        :param withVariables: if true variables will be substituted
        :param withVariables: :obj:`bool`
        :param onlyCache: if true create only cache
        :param onlyCache: :obj:`bool`
        :returns: merged components
        :rtype: :obj:`str`
        """
        xml = ""
        if self.__mydb:
            cached = [nm for nm in names if nm.startswith("__configuration_")]
            if cached:
                allnames, xmls = self.__dependentComponents(
                    list(set(names)))
            else:
                allnames, xmls = self.__dependentComponents(
                    list(set(self.__mydb.mandatory() + names)))
            allnames = list(set(allnames))
            # fetched by __dependentComponents
            if all(nm in xmls for nm in allnames):
                comps = [xmls[nm] for nm in allnames]
            else:
                comps = self.__mydb.components(allnames)
            xml = self.__merge(comps, skip=withVariables)
            if withVariables:
                xml = self.__attachDataSources(
                   self.__attachComponents(
                       xml, onlyexisting=True), onlyexisting=True)
                self.xmlcache = xml or ""
                if onlyCache:
                    return self.xmlcache
                if xml is not None:
                    comps = [xml]
                    cpvars = self.__variableComponentValues(comps)
                    comps = [self.__attachVariables(cp, cpvars)
                             for cp in comps]
                    xml = self.__merge(comps)
        return xml if xml is not None else ""

    def __merge(self, xmls, skip=False):
        """ merges the give component xmls

        :param xmls: list of component xmls
        :type xmls: :obj:`list` <:obj:`str`>
        :returns: merged components
        :rtype: :obj:`str`
        """
        mgr = Merger()
        if not skip:
            mgr.switchdatasources = json.loads(self.stepdatasources)
            mgr.linkdatasources = json.loads(self.linkdatasources)
            mgr.extralinkdatasources = json.loads(self.extralinkdatasources)
            mgr.canfaildatasources = json.loads(self.canfaildatasources)
            mgr.extralinkpath = self.__splitExtraPath(self.extraLinkPath)
        mgr.skip = skip
        mgr.collect(xmls)
        mgr.merge()
        return mgr.toString()

    def __splitExtraPath(self, extrapath):
        """ split extra path to names and types

        :param extrapath: extra link path
        :type extrapath: :obj:`str`
        :returns: list of name an type of extra link path groups
        :rtype: :obj:`list` <[:obj:`str`, :obj:`str`]>
        """
        epath = []
        if extrapath:
            path = extrapath.split("/")
            for nd in path:
                if ":" in nd:
                    snd = nd.split(":")
                    if snd[0] and snd[1]:
                        epath.append([snd[0], snd[1]])
                    elif snd[1] and len(snd[1]) > 2:
                        epath.append([snd[0][2:], snd[1]])
                    else:
                        epath.append([snd[0], "NX" + snd[0]])

                elif nd.startswith("NX") and len(nd) > 2:
                    epath.append([nd[0][2:], nd[1]])
                else:
                    epath.append([nd[0], "NX" + nd[0]])
        return epath

    def createCache(self, names):
        """ creates the final configuration string in the xmlstring attribute

        :param names: list of component names
        :type names: :obj:`list` <:obj:`str`>
        """
        self.__mergeVars(names, withVariables=True, onlyCache=True)
        self._streams.info("XMLConfigurator::createConfiguration() "
                           "- Create configuration")

    def createConfiguration(self, names):
        """ creates the final configuration string in the xmlstring attribute

        :param names: list of component names
        :type names: :obj:`list` <:obj:`str`>
        """
        cnf = self.__mergeVars(names, withVariables=True)
        cnf = self.__instantiate(cnf)
        cnfMerged = self.__merge([cnf])
        if cnfMerged and hasattr(cnfMerged, "strip") and cnfMerged.strip():
            reparsed = et.fromstring(
                bytes(cnfMerged, "UTF-8"),
                parser=XMLParser(collect_ids=False))
            xmls = _tostr(etree.tostring(reparsed, encoding='unicode',
                                         method='xml', pretty_print=True))
            if xmls.startswith("<?xml"):
                self.xmlstring = xmls
            else:
                self.xmlstring = \
                    "<?xml version='1.0' encoding='utf-8'?>" + xmls
        else:
            self.xmlstring = ''
        self._streams.info("XMLConfigurator::createConfiguration() "
                           "- Create configuration")


if __name__ == "__main__":

    try:
        #: (:class:`nxsconfigserver.XMLConfigurator.XMLConfigurator`)  \
        #:     configurer object
        conf = XMLConfigurator()
        conf.jsonsettings = '{"database":"nxsconfig", '\
            '"read_default_file":"/etc/my.cnf"}'
        conf.open()
        print(conf.availableComponents())
        conf.createConfiguration(["scan2", "scan2", "scan2"])
        print(conf.xmlstring)
    finally:
        if conf:
            conf.close()
