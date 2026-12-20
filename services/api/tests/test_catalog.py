"""Integration checks against the read-only operational catalog."""
import unittest
import test_api as api
import db


@unittest.skipUnless(db.IDENTITY, "set SHOPFLOW_CONTRACTS to the reviewed contracts directory")
class Catalog(unittest.TestCase):
    setUpClass = classmethod(api.MainApiTests.setUpClass.__func__)
    tearDownClass = classmethod(api.MainApiTests.tearDownClass.__func__)

    def test_catalog(self):
        path = "/api/industry-catalog"
        for headers, code in [({},401), (api.auth_user(),401), ({"X-Shop-Token":"shop"},403)]:
            self.assertEqual(self.client.request("GET",path,headers=headers).status,code)
        result = self.client.request("GET",path,headers=api.auth_user("alice","local"))
        self.assertEqual(result.status,200)
        data = result.json()
        self.assertEqual(data,dict(catalogVersion=1,catalog=db.GROUPS,identity=db.IDENTITY))
        self.assertEqual((len(data["catalog"]),len(db.TAGS)),(45,782))
        self.assertEqual(db.TAGS["奶茶店"]["id"],"t_199eec74851643639037f9e60a27f917")
        self.assertEqual(db.TAGS["奶茶店"]["groupId"],"g_11929dbe8b644758b9c32cc287f2deed")
        self.assertEqual(db.LEGACY["cafe_drinks"],"t_bc7d761e3eef43dfb5b90b7d21873f19")
        for group in data["catalog"]:
            for label in group["tags"]:
                tag = db.TAGS[label]
                self.assertEqual(tag["groupId"],db.IDENTITY["groups"][group["group"]]["id"])
                shop = api.create_shop(self.client,name=label,category=tag["id"]).json()
                url = "/api/shops/"+shop["id"]
                saved = self.client.request("GET",url,headers=api.auth_user()).json()
                self.assertEqual((saved["category"],saved["tagId"],saved["groupId"],saved["catalogVersion"]),
                                 (tag["id"],tag["id"],tag["groupId"],1))

    def test_correction(self):
        shop = api.create_shop(self.client,category="cafe_drinks").json()
        url = "/api/shops/"+shop["id"]
        self.assertEqual(shop["tagId"],db.LEGACY["cafe_drinks"])
        self.assertEqual(shop["category"],"cafe_drinks")
        profile = dict(offer="门票",sellingPoints="特展",priceLimits="学生票",channel="vertical")
        change = dict(category=db.TAGS["博物馆"]["id"],profile=profile)
        self.assertEqual(api.post_json(self.client,url,change,api.auth_user("bob")).status,403)
        result = api.post_json(self.client,url,change,api.auth_user())
        self.assertEqual(result.status,200,result.body)
        self.assertEqual(result.json()["profile"],profile)
        self.assertEqual(result.json()["tagId"],change["category"])
        self.assertEqual(api.post_json(self.client,url,dict(category="unknown"),api.auth_user()).status,422)
        self.assertEqual(api.post_json(self.client,url,dict(profile={"authorized":True}),api.auth_user()).status,422)
        self.assertEqual(api.post_json(self.client,url,dict(category="hotpot"),api.auth_user()).json().get("profile"),None)
