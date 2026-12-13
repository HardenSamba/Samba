# Unix SMB/CIFS implementation.
# Tests of the AD Recycle Bin handling ("harden:recycle bin = yes")
#
# Copyright (C) HardenSamba contributors 2026
#
# This program is free software; you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation; either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <http://www.gnu.org/licenses/>.
#

"""The AD Recycle Bin with "harden:recycle bin = yes" ([MS-ADTS]
3.1.1.5.5, 3.1.1.5.3.7, 3.1.1.9.1), on domains provisioned for the test:
enabling it as an Enterprise Admin, the conversion of the tombstones,
deleted objects that keep their attributes, restore, recycle, the
deactivated links, the lifetimes, the garbage collection and dbcheck."""

import logging
import shutil
import tempfile
import time
import uuid

import ldb
from samba import dsdb
from samba.auth import system_session, admin_session
from samba.dbchecker import dbcheck
from samba.provision import provision
from samba.samdb import SamDB
from samba.tests import TestCase

RECYCLE_BIN_GUID = "766ddcd8-acd0-445e-f3b9-a7f9b6744f2a"
DAY = 24 * 60 * 60

# change an object as dbcheck does, even when it is not writable here
DBCHECK_CONTROLS = ["show_recycled:1", "relax:0",
                    "local_oid:%s:0" % dsdb.DSDB_CONTROL_DBCHECK,
                    "local_oid:%s:0" %
                    dsdb.DSDB_CONTROL_DBCHECK_MODIFY_RO_REPLICA]


class RecycleBinTestCase(TestCase):
    """A domain provisioned for the test, with "harden:recycle bin".

    Every class provisions the same domain names, in its own
    directory: the schema is global to the process."""

    realm_prefix = "rb"

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.tempdir = tempfile.mkdtemp(prefix="recycle_bin")
        result = provision(logging.getLogger("selftest"),
                           system_session(), targetdir=cls.tempdir,
                           realm="%s.samba.example.com" % cls.realm_prefix,
                           domain=("%sDOM" % cls.realm_prefix).upper(),
                           hostname="%sdc" % cls.realm_prefix,
                           use_ntvfs=True,
                           serverrole="active directory domain controller",
                           dns_backend="NONE",
                           dom_for_fun_level=dsdb.DS_DOMAIN_FUNCTION_2008_R2)
        cls.lp = result.lp
        cls.lp.set("harden:recycle bin", "yes")
        url = cls.lp.samdb_url()
        cls.system = SamDB(url=url, session_info=system_session(cls.lp),
                           lp=cls.lp)
        domain_sid = cls.system.get_domain_sid()
        cls.samdb = SamDB(url=url, lp=cls.lp,
                          session_info=admin_session(cls.lp, domain_sid))
        cls.base_dn = cls.samdb.get_default_basedn()
        cls.ds_dn = ("CN=Directory Service,CN=Windows NT,CN=Services,%s" %
                     cls.system.get_config_basedn())

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tempdir, ignore_errors=True)
        super().tearDownClass()

    @classmethod
    def _enable(cls):
        """enabled by the Administrator (an Enterprise Admin), not only
        by the system account"""
        m = ldb.Message()
        m.dn = ldb.Dn(cls.samdb, "")
        m["enableOptionalFeature"] = ldb.MessageElement(
            "%s:%s" % (cls.samdb.get_partitions_dn(), RECYCLE_BIN_GUID),
            ldb.FLAG_MOD_ADD, "enableOptionalFeature")
        cls.samdb.modify(m)

    @classmethod
    def _strip_isrecycled(cls, guid):
        """make a tombstone look like one of an older DC"""
        m = ldb.Message()
        m.dn = ldb.Dn(cls.system, "<GUID=%s>" % guid)
        m["isRecycled"] = ldb.MessageElement([], ldb.FLAG_MOD_DELETE,
                                             "isRecycled")
        cls.system.modify(m, controls=["show_recycled:1", "relax:0"])

    @classmethod
    def _set_instance_type(cls, guid, value):
        """0: as an object of a partial replica (global catalog), which
        can't be changed here; 4 (INSTANCE_TYPE_WRITE): writable"""
        m = ldb.Message()
        m.dn = ldb.Dn(cls.system, "<GUID=%s>" % guid)
        m["instanceType"] = ldb.MessageElement(str(value),
                                               ldb.FLAG_MOD_REPLACE,
                                               "instanceType")
        cls.system.modify(m, controls=DBCHECK_CONTROLS)

    @classmethod
    def _deleted_user(cls, name):
        """the GUID of a new user, deleted"""
        dn = cls._add_user(cls.samdb, name)
        cls.samdb.delete(dn)
        return cls._guid_of_deleted(cls.system, name)

    def _set_lifetimes(self, tombstone, deleted):
        """the lifetimes in days, None to remove the attribute; put back
        as provisioned at the end of the test"""
        def set_them(tombstone, deleted):
            m = ldb.Message()
            m.dn = ldb.Dn(self.system, self.ds_dn)
            for (attr, value) in (("tombstoneLifetime", tombstone),
                                  ("msDS-DeletedObjectLifetime", deleted)):
                if value is None:
                    m[attr] = ldb.MessageElement([], ldb.FLAG_MOD_REPLACE,
                                                 attr)
                else:
                    m[attr] = ldb.MessageElement(str(value),
                                                 ldb.FLAG_MOD_REPLACE, attr)
            self.system.modify(m)
        set_them(tombstone, deleted)
        self.addCleanup(set_them, 180, None)

    def _gc(self, days_from_now):
        """garbage collection of the domain NC, as if it ran later"""
        return self.system.garbage_collect_tombstones(
            [str(self.base_dn)], int(time.time() + days_from_now * DAY))

    def _exists(self, guid):
        res = self.system.search(base=self.base_dn, scope=ldb.SCOPE_SUBTREE,
                                 expression="(objectGUID=%s)" % guid,
                                 attrs=["isRecycled", "description"],
                                 controls=["show_deleted:1",
                                           "show_recycled:1"])
        return res[0] if len(res) == 1 else None

    def _dbcheck(self):
        chk = dbcheck(self.system, quiet=True)
        return chk

    @staticmethod
    def _add_user(samdb, name, parent=None):
        dn = "CN=%s,%s" % (name, parent or ("CN=Users,%s" %
                                             samdb.get_default_basedn()))
        samdb.add({"dn": dn, "objectClass": "user",
                   "sAMAccountName": name,
                   "description": "kept by the Recycle Bin"})
        return dn

    @staticmethod
    def _guid_of_deleted(samdb, name):
        res = samdb.search(base=samdb.get_default_basedn(),
                           scope=ldb.SCOPE_SUBTREE,
                           expression="(&(isDeleted=TRUE)(name=%s*))" % name,
                           attrs=["objectGUID"],
                           controls=["show_deleted:1", "show_recycled:1"])
        assert len(res) == 1, res
        return samdb.schema_format_value("objectGUID",
                                         res[0]["objectGUID"][0]).decode()

    def _deleted(self, guid, attrs=None):
        res = self.system.search(base="<GUID=%s>" % guid,
                                 scope=ldb.SCOPE_BASE, attrs=attrs or ["*"],
                                 controls=["show_deleted:1",
                                           "show_recycled:1"])
        self.assertEqual(len(res), 1)
        return res[0]

    def _restore(self, guid, new_dn, controls=None):
        m = ldb.Message()
        m.dn = ldb.Dn(self.samdb, "<GUID=%s>" % guid)
        m["isDeleted"] = ldb.MessageElement([], ldb.FLAG_MOD_DELETE,
                                            "isDeleted")
        m["distinguishedName"] = ldb.MessageElement(
            [str(new_dn)], ldb.FLAG_MOD_REPLACE, "distinguishedName")
        self.samdb.modify(m, controls=controls or ["show_deleted:1"])

    def _new_group(self, member):
        gname = "rbg%s" % uuid.uuid4().hex[:6]
        self.samdb.newgroup(gname)
        self.samdb.add_remove_group_members(gname, [member],
                                            add_members_operation=True)
        return "CN=%s,CN=Users,%s" % (gname, self.base_dn)

    def _new_user(self, parent=None):
        name = "rb%s" % uuid.uuid4().hex[:8]
        return (name, self._add_user(self.samdb, name, parent))


class RecycleBinTests(RecycleBinTestCase):
    """Enabled in the forest, by the Administrator"""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()

        # a tombstone made before the Recycle Bin is enabled, without
        # isRecycled (as an older DC leaves them)
        cls.old_guid = cls._deleted_user("oldtomb")
        cls._strip_isrecycled(cls.old_guid)

        # tombstones made before, which we strip after: as on a DC that
        # did not convert its tombstones yet (test_convert)
        cls.conv_old_guid = cls._deleted_user("convold")
        cls.conv_ro_guid = cls._deleted_user("convro")

        # a tombstone of an older DC as in a partial replica (a global
        # catalog): it can't be changed here, and the activation must
        # not fail on it
        cls.enable_ro_guid = cls._deleted_user("enablero")
        cls._strip_isrecycled(cls.enable_ro_guid)
        cls._set_instance_type(cls.enable_ro_guid, 0)

        cls._enable()

        res = cls.system.search(base="<GUID=%s>" % cls.enable_ro_guid,
                                scope=ldb.SCOPE_BASE, attrs=["isRecycled"],
                                controls=["show_deleted:1",
                                          "show_recycled:1"])
        cls.enable_ro_recycled = "isRecycled" in res[0]
        cls._set_instance_type(cls.enable_ro_guid, 4)
        # what is deleted from now on is deleted after the Recycle Bin
        # was enabled (the times have a one second resolution)
        time.sleep(1.5)

    def test_enabled_in_forest(self):
        res = self.samdb.search(base=self.samdb.get_partitions_dn(),
                                scope=ldb.SCOPE_BASE,
                                attrs=["msDS-EnabledFeature"])
        values = [str(v) for v in res[0]["msDS-EnabledFeature"]]
        self.assertTrue(any("Recycle Bin Feature" in v for v in values))

    def test_old_tombstone_recycled(self):
        """Enabling the Recycle Bin turns the tombstones into recycled
        objects"""
        msg = self._deleted(self.old_guid, ["isRecycled"])
        self.assertEqual(str(msg["isRecycled"][0]), "TRUE")

    def test_activation_partial_replica(self):
        """The activation leaves the tombstones of a partial replica as
        they are (they get isRecycled by replication)"""
        self.assertFalse(self.enable_ro_recycled)

    def test_deleted_objects_containers(self):
        """The Deleted Objects containers are not recycled"""
        res = self.system.search(base="", scope=ldb.SCOPE_BASE,
                                 attrs=["namingContexts"])
        ncs = [str(nc) for nc in res[0]["namingContexts"]]
        checked = 0
        for nc in ncs:
            if nc.lower() == str(self.system.get_schema_basedn()).lower():
                continue
            res = self.system.search(
                base="<WKGUID=%s,%s>" % (
                    dsdb.DS_GUID_DELETED_OBJECTS_CONTAINER, nc),
                scope=ldb.SCOPE_BASE,
                attrs=["isDeleted", "isRecycled"],
                controls=["show_deleted:1", "show_recycled:1"])
            self.assertEqual(len(res), 1)
            self.assertEqual(str(res[0]["isDeleted"][0]), "TRUE")
            self.assertNotIn("isRecycled", res[0])
            checked += 1
        self.assertGreaterEqual(checked, 2)

    def _feature_on_ntds_dsa(self):
        res = self.system.search(base=self.system.get_dsServiceName(),
                                 scope=ldb.SCOPE_BASE,
                                 attrs=["msDS-EnabledFeature"])
        return [str(v) for v in res[0].get("msDS-EnabledFeature", [])]

    def _unlist_feature(self, features):
        m = ldb.Message()
        m.dn = ldb.Dn(self.system, self.system.get_dsServiceName())
        m["msDS-EnabledFeature"] = ldb.MessageElement(
            features, ldb.FLAG_MOD_DELETE, "msDS-EnabledFeature")
        self.system.modify(m)
        self.assertEqual(self._feature_on_ntds_dsa(), [])

    def test_convert(self):
        """The conversion a DC runs (from its KCC) when it sees the
        Recycle Bin enabled in the forest: only the tombstones deleted
        before it was enabled, only in the writable NCs, once"""
        # this DC enabled it: done already
        self.assertEqual(self.system.recycle_bin_convert(), (False, 0))

        # tombstones of an older DC, deleted before the Recycle Bin was
        # enabled; one of them as in a partial replica (instanceType
        # without INSTANCE_TYPE_WRITE: it can't be changed here)
        self._strip_isrecycled(self.conv_old_guid)
        self._strip_isrecycled(self.conv_ro_guid)
        self._set_instance_type(self.conv_ro_guid, 0)
        self.addCleanup(self._set_instance_type, self.conv_ro_guid, 4)
        # a deleted object of the Recycle Bin
        new_guid = self._deleted_user("convnew%s" % uuid.uuid4().hex[:6])

        # as on a DC that did not see the feature yet
        features = self._feature_on_ntds_dsa()
        self.assertEqual(len(features), 1)
        self._unlist_feature(features)

        # the tombstones were made seconds before the enablement: with
        # the default clock skew (as the KCC runs it) they are taken as
        # deletions of the Recycle Bin on a DC whose clock runs behind,
        # and left alone
        self.assertEqual(self.system.recycle_bin_convert(), (True, 0))
        msg = self._deleted(self.conv_old_guid, ["isRecycled"])
        self.assertNotIn("isRecycled", msg)
        self.assertEqual(self._feature_on_ntds_dsa(), features)
        self._unlist_feature(features)

        # without the margin: conv_old_guid, and enable_ro_guid (the
        # activation left it as in a partial replica, it is writable
        # now, as on a DC that holds its NC)
        self.assertEqual(self.system.recycle_bin_convert(clock_skew=0),
                         (True, 2))

        msg = self._deleted(self.conv_old_guid, ["isRecycled"])
        self.assertEqual(str(msg["isRecycled"][0]), "TRUE")
        msg = self._deleted(self.enable_ro_guid, ["isRecycled"])
        self.assertEqual(str(msg["isRecycled"][0]), "TRUE")
        msg = self._deleted(self.conv_ro_guid, ["isRecycled"])
        self.assertNotIn("isRecycled", msg)
        msg = self._deleted(new_guid, ["isRecycled", "description"])
        self.assertNotIn("isRecycled", msg)
        self.assertEqual(str(msg["description"][0]), "kept by the Recycle Bin")
        self.assertEqual(self._feature_on_ntds_dsa(), features)

        # once
        self._strip_isrecycled(self.conv_old_guid)
        self.assertEqual(self.system.recycle_bin_convert(clock_skew=0),
                         (False, 0))
        msg = self._deleted(self.conv_old_guid, ["isRecycled"])
        self.assertNotIn("isRecycled", msg)

    def test_dbcheck(self):
        """dbcheck finds nothing wrong with the links of a deleted
        object and the links to it, kept for a restore"""
        (name, dn) = self._new_user()
        self._new_group(name)
        self.samdb.delete(dn)

        controls = ["show_deleted:1", "show_recycled:1", "search_options:1:2"]
        chk = self._dbcheck()
        self.assertTrue(chk.recycle_bin_enabled)
        self.assertEqual(chk.check_database(DN=None, controls=controls), 0)

        # as dbcheck would see them without "harden:recycle bin": the
        # link from the group and the backlink of the deleted user
        chk = self._dbcheck()
        chk.recycle_bin_enabled = False
        self.assertGreaterEqual(chk.check_database(DN=None,
                                                   controls=controls), 2)

    def test_delete_keeps_attributes(self):
        (name, dn) = self._new_user()
        self.samdb.delete(dn)
        guid = self._guid_of_deleted(self.system, name)
        msg = self._deleted(guid)
        self.assertEqual(str(msg["isDeleted"][0]), "TRUE")
        self.assertNotIn("isRecycled", msg)
        self.assertEqual(str(msg["description"][0]), "kept by the Recycle Bin")
        self.assertEqual(str(msg["msDS-LastKnownRDN"][0]), name)
        self.assertEqual(str(msg["lastKnownParent"][0]).lower(),
                         ("CN=Users,%s" % self.base_dn).lower())

    def test_restore_user(self):
        """The restore keeps the attributes and the group memberships"""
        (name, dn) = self._new_user()
        group = self._new_group(name)
        res = self.samdb.search(base=dn, scope=ldb.SCOPE_BASE,
                                attrs=["primaryGroupID", "accountExpires"])
        before = res[0]
        self.samdb.delete(dn)
        guid = self._guid_of_deleted(self.system, name)

        self._restore(guid, dn)

        res = self.samdb.search(base=dn, scope=ldb.SCOPE_BASE,
                                attrs=["description", "memberOf",
                                       "primaryGroupID", "accountExpires",
                                       "sAMAccountType", "objectCategory",
                                       "isDeleted", "isRecycled"])
        self.assertEqual(len(res), 1)
        msg = res[0]
        self.assertNotIn("isDeleted", msg)
        self.assertNotIn("isRecycled", msg)
        self.assertEqual(str(msg["description"][0]), "kept by the Recycle Bin")
        self.assertIn("sAMAccountType", msg)
        self.assertIn("objectCategory", msg)
        self.assertEqual(str(msg["primaryGroupID"][0]),
                         str(before["primaryGroupID"][0]))
        self.assertEqual(str(msg["accountExpires"][0]),
                         str(before["accountExpires"][0]))
        self.assertIn(group.lower(),
                      [str(v).lower() for v in msg.get("memberOf", [])])

    def test_restore_without_control(self):
        """The restore works without the Show Deleted control too, on
        the DN of the deleted object (as our ADWS service sends it)"""
        (name, dn) = self._new_user()
        self.samdb.delete(dn)
        guid = self._guid_of_deleted(self.system, name)
        deleted = self._deleted(guid, ["distinguishedName"])

        m = ldb.Message()
        m.dn = deleted.dn
        m["isDeleted"] = ldb.MessageElement([], ldb.FLAG_MOD_DELETE,
                                            "isDeleted")
        m["distinguishedName"] = ldb.MessageElement(
            [str(dn)], ldb.FLAG_MOD_REPLACE, "distinguishedName")
        self.samdb.modify(m)

        res = self.samdb.search(base=dn, scope=ldb.SCOPE_BASE,
                                attrs=["description"])
        self.assertEqual(str(res[0]["description"][0]),
                         "kept by the Recycle Bin")

    def test_delete_restore_delete(self):
        (name, dn) = self._new_user()
        self.samdb.delete(dn)
        guid = self._guid_of_deleted(self.system, name)
        self._restore(guid, dn)
        self.samdb.delete(dn)
        msg = self._deleted(guid, ["isDeleted", "msDS-LastKnownRDN"])
        self.assertEqual(str(msg["isDeleted"][0]), "TRUE")
        self.assertEqual([str(v) for v in msg["msDS-LastKnownRDN"]], [name])

    def test_recycle_deleted_object(self):
        """Deleting a deleted object recycles it, and a recycled object
        can't be restored"""
        (name, dn) = self._new_user()
        self.samdb.delete(dn)
        guid = self._guid_of_deleted(self.system, name)
        deleted = self._deleted(guid, ["distinguishedName"])

        self.samdb.delete(deleted.dn, controls=["show_deleted:1"])
        msg = self._deleted(guid)
        self.assertEqual(str(msg["isRecycled"][0]), "TRUE")
        self.assertNotIn("description", msg)

        # a recycled object is not visible with the Show Deleted control
        try:
            self._restore(guid, dn)
            self.fail("a recycled object was restored")
        except ldb.LdbError as e:
            self.assertEqual(e.args[0], ldb.ERR_NO_SUCH_OBJECT)
        # and can't be restored when it is (Show Recycled)
        try:
            self._restore(guid, dn, controls=["show_deleted:1",
                                              "show_recycled:1"])
            self.fail("a recycled object was restored")
        except ldb.LdbError as e:
            self.assertEqual(e.args[0], ldb.ERR_UNWILLING_TO_PERFORM)

        try:
            self.samdb.delete(msg.dn, controls=["show_deleted:1",
                                                "show_recycled:1"])
            self.fail("a recycled object was deleted")
        except ldb.LdbError as e:
            self.assertEqual(e.args[0], ldb.ERR_UNWILLING_TO_PERFORM)

    def test_restore_missing_parent(self):
        ou = "OU=rbou%s,%s" % (uuid.uuid4().hex[:6], self.base_dn)
        self.samdb.create_ou(ou)
        (name, dn) = self._new_user(parent=ou)
        self.samdb.delete(dn)
        self.samdb.delete(ou)
        guid = self._guid_of_deleted(self.system, name)
        try:
            self._restore(guid, dn)
            self.fail("restored below a deleted OU")
        except ldb.LdbError as e:
            self.assertEqual(e.args[0], ldb.ERR_NO_SUCH_OBJECT)
            self.assertIn("2089", e.args[1].upper())

    def test_deactivated_links(self):
        """The links to and from a deleted object are hidden"""
        (name, dn) = self._new_user()
        group = self._new_group(name)
        self.samdb.delete(dn)

        res = self.samdb.search(base=group, scope=ldb.SCOPE_BASE,
                                attrs=["member"])
        self.assertNotIn("member", res[0])

        res = self.samdb.search(base=group, scope=ldb.SCOPE_BASE,
                                attrs=["member"],
                                controls=["show_deactivated_link:1"])
        self.assertEqual(len(res[0]["member"]), 1)

        guid = self._guid_of_deleted(self.system, name)
        res = self.samdb.search(base="<GUID=%s>" % guid,
                                scope=ldb.SCOPE_BASE, attrs=["memberOf"],
                                controls=["show_deleted:1"])
        self.assertNotIn("memberOf", res[0])


class RecycleBinGarbageCollectionTests(RecycleBinTestCase):
    """The garbage collection once the Recycle Bin is enabled"""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._enable()

    def test_recycled_then_removed(self):
        """A deleted object is recycled after the deleted-object
        lifetime, then removed after the tombstone lifetime"""
        self._set_lifetimes(10, 5)
        guid = self._deleted_user("gc%s" % uuid.uuid4().hex[:6])

        self._gc(4)
        msg = self._exists(guid)
        self.assertNotIn("isRecycled", msg)
        self.assertEqual(str(msg["description"][0]), "kept by the Recycle Bin")

        self._gc(6)
        msg = self._exists(guid)
        self.assertEqual(str(msg["isRecycled"][0]), "TRUE")
        self.assertNotIn("description", msg)

        # the tombstone lifetime counts from the recycling (now)
        self._gc(9)
        self.assertIsNotNone(self._exists(guid))
        self._gc(11)
        self.assertIsNone(self._exists(guid))

    def test_deleted_object_lifetime_fallback(self):
        """Without msDS-DeletedObjectLifetime, the tombstone lifetime"""
        self._set_lifetimes(10, None)
        guid = self._deleted_user("gcf%s" % uuid.uuid4().hex[:6])

        self._gc(9)
        self.assertNotIn("isRecycled", self._exists(guid))
        self._gc(11)
        msg = self._exists(guid)
        self.assertEqual(str(msg["isRecycled"][0]), "TRUE")


class RecycleBinDisabledTests(RecycleBinTestCase):
    """"harden:recycle bin", but the Recycle Bin is not enabled"""

    def test_tombstone_lifetime_default(self):
        """60 days when tombstoneLifetime is not set, as on Windows"""
        self._set_lifetimes(None, None)
        self.assertEqual(self._dbcheck().tombstoneLifetime, 60)
        guid = self._deleted_user("tl%s" % uuid.uuid4().hex[:6])

        self._gc(59)
        self.assertIsNotNone(self._exists(guid))
        self._gc(61)
        self.assertIsNone(self._exists(guid))

    def test_tombstone_lifetime_minimum(self):
        """at least 2 days"""
        self._set_lifetimes(1, 1)
        chk = self._dbcheck()
        self.assertEqual(chk.tombstoneLifetime, 2)
        self.assertEqual(chk.deletedObjectLifetime, 2)
        guid = self._deleted_user("tm%s" % uuid.uuid4().hex[:6])

        self._gc(1.5)
        self.assertIsNotNone(self._exists(guid))
        self._gc(2.5)
        self.assertIsNone(self._exists(guid))

    def test_deleted_object_lifetime(self):
        chk = self._dbcheck()
        self.assertEqual(chk.tombstoneLifetime, 180)
        self.assertEqual(chk.deletedObjectLifetime, 180)
        self.assertFalse(chk.recycle_bin_enabled)
        self._set_lifetimes(180, 30)
        self.assertEqual(self._dbcheck().deletedObjectLifetime, 30)

    def test_garbage_collection(self):
        """Without the Recycle Bin, the tombstones, with isRecycled or
        not, are removed after the tombstone lifetime, not recycled
        after the deleted-object lifetime"""
        self._set_lifetimes(180, 10)
        guid = self._deleted_user("gco%s" % uuid.uuid4().hex[:6])
        old_guid = self._deleted_user("gcl%s" % uuid.uuid4().hex[:6])
        self._strip_isrecycled(old_guid)

        self._gc(11)
        self.assertEqual(str(self._exists(guid)["isRecycled"][0]), "TRUE")
        self.assertNotIn("isRecycled", self._exists(old_guid))

        self._gc(181)
        self.assertIsNone(self._exists(guid))
        self.assertIsNone(self._exists(old_guid))

    def test_convert(self):
        """Nothing to convert"""
        self.assertEqual(self.system.recycle_bin_convert(), (False, 0))
