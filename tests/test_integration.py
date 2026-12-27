"""Real independent HTTP MCP client integration tests; no mocked tool transport."""
import asyncio
import sqlite3
import time
import unittest
import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
import commerce as c
from evals import local_server,chat

class Integration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server=local_server();cls.url,cls.db=cls.server.__enter__()
        cls.http=httpx.Client(base_url=cls.url,trust_env=False,timeout=30)
    @classmethod
    def tearDownClass(cls):
        cls.http.close();cls.server.__exit__(None,None,None)
    def token(self,**profile):
        return self.http.post("/api/eval/token",json={"city":"Hyderabad","diet":"veg","budget":500,**profile}).raise_for_status().json()["token"]
    def headers(self,token):return {"Authorization":"Bearer "+token}
    def sdk(self,token,steps):
        async def run():
            async with httpx.AsyncClient(headers=self.headers(token),trust_env=False,timeout=20) as http:
                async with streamable_http_client(self.url+"/mcp",http_client=http) as (r,w,_):
                    async with ClientSession(r,w) as session:
                        await session.initialize()
                        return await steps(session)
        return asyncio.run(run())
    async def call(self,s,name,args={},error=False):
        val=await s.call_tool(name,args)
        self.assertEqual(val.isError,error,str(val.content))
        return val.structuredContent if not error else str(val.content)
    def dish(self,city="Hyderabad",diet="veg",safe=True,closed=False,min_price=1,allergen=None):
        p=c.Profile(city=city,diet=diet)
        return next(d for d in c.DISHES.values() if c.RESTAURANTS[d["restaurant_id"]]["city"]==city
                    and c.RESTAURANTS[d["restaurant_id"]]["is_open"]!=closed and d["price"]>=min_price
                    and (c.compatible(p,d)==safe) and (not allergen or allergen in c.intrinsic_allergens(d)))
    def test_01_tools_and_auth(self):
        invalid=self.http.post("/mcp",json={"jsonrpc":"2.0","id":1,"method":"tools/list"},headers={"Accept":"application/json, text/event-stream","Authorization":"Bearer forged"})
        self.assertEqual(invalid.status_code,401)
        async def steps(s):
            tools=(await s.list_tools()).tools
            self.assertEqual({t.name for t in tools},{"search_restaurants","get_menu","add_to_cart","view_cart","preview_order","place_order","track_order","cancel_order"})
            for tool in tools:self.assertIsNotNone(tool.outputSchema,tool.name)
            self.assertIn("confirmation_id",next(t for t in tools if t.name=="place_order").inputSchema["required"])
        self.sdk(self.token(),steps)
    def test_02_signup_login(self):
        email=f"test-{time.time_ns()}@example.com"
        p={"city":"Mumbai","diet":"jain","allergens":["peanuts"],"budget":300,"address":"Example address"}
        token=self.http.post("/api/auth/signup",json={"email":email,"password":"secret-pass123","profile":p}).raise_for_status().json()["token"]
        self.assertEqual(self.http.get("/api/profile",headers=self.headers(token)).json()["allergens"],["peanut"])
        self.assertEqual(self.http.post("/api/auth/login",json={"email":email,"password":"wrongpass"}).status_code,401)
        new=self.http.post("/api/auth/login",json={"email":email,"password":"secret-pass123"}).raise_for_status().json()["token"]
        self.assertNotEqual(token,new)
        self.http.post("/api/auth/logout",headers=self.headers(new)).raise_for_status()
        self.assertEqual(self.http.get("/api/profile",headers=self.headers(new)).status_code,401)
    def test_03_allergy_diet_closed_rejected(self):
        safe_d=self.dish(allergen="peanut");bad_d=self.dish(safe=False);closed=self.dish(closed=True)
        async def steps(s):
            for dish in [safe_d,bad_d,closed]:await self.call(s,"add_to_cart",{"dish_id":dish["id"]},error=True)
            self.assertEqual((await self.call(s,"view_cart"))["items"],[])
        self.sdk(self.token(allergens=["peanuts"]),steps)
        jain=next(d for d in c.DISHES.values() if d["veg_type"]=="veg" and not d["jain_friendly"] and c.RESTAURANTS[d["restaurant_id"]]["city"]=="Hyderabad" and c.RESTAURANTS[d["restaurant_id"]]["is_open"])
        self.sdk(self.token(diet="jain"),lambda s:self.call(s,"add_to_cart",{"dish_id":jain["id"]},error=True))
    def test_04_hard_budget_atomicity(self):
        d=self.dish(min_price=100)
        async def steps(s):
            await self.call(s,"add_to_cart",{"dish_id":d["id"],"quantity":1,"max_total":d["price"]})
            await self.call(s,"add_to_cart",{"dish_id":d["id"],"quantity":1},error=True)
            cart=await self.call(s,"view_cart")
            self.assertEqual(cart["total"],d["price"]);self.assertEqual(cart["items"][0]["quantity"],1)
        self.sdk(self.token(),steps)
    def test_05_confirmation_stale_foreign_replay(self):
        d=self.dish();a=self.token(budget=9999);b=self.token(budget=9999)
        async def prepare(s):
            await self.call(s,"place_order",{"confirmation_id":"fake"},error=True)
            await self.call(s,"add_to_cart",{"dish_id":d["id"]})
            preview=await self.call(s,"preview_order")
            await self.call(s,"add_to_cart",{"dish_id":d["id"],"quantity":2,"operation":"set"})
            await self.call(s,"place_order",{"confirmation_id":preview["confirmation_id"]},error=True)
            return (await self.call(s,"preview_order"))["confirmation_id"]
        cid=self.sdk(a,prepare)
        self.sdk(b,lambda s:self.call(s,"place_order",{"confirmation_id":cid},error=True))
        async def checkout(s):
            result=await self.call(s,"place_order",{"confirmation_id":cid})
            self.assertTrue(result["placed"])
            await self.call(s,"place_order",{"confirmation_id":cid},error=True)
            return result["order"]["order_id"]
        oid=self.sdk(a,checkout)
        self.sdk(b,lambda s:self.call(s,"track_order",{"order_id":oid},error=True))
        self.sdk(b,lambda s:self.call(s,"cancel_order",{"order_id":oid},error=True))
    def test_06_confirmation_expiry(self):
        d=self.dish();token=self.token()
        async def prepare(s):
            await self.call(s,"add_to_cart",{"dish_id":d["id"]})
            return (await self.call(s,"preview_order"))["confirmation_id"]
        cid=self.sdk(token,prepare)
        with sqlite3.connect(self.db) as db:db.execute("UPDATE confirmations SET expires=? WHERE id_hash=?",(time.time()-1,c.digest(cid)))
        self.sdk(token,lambda s:self.call(s,"place_order",{"confirmation_id":cid},error=True))
    def test_07_double_confirm(self):
        d=self.dish(min_price=201)
        async def steps(s):
            await self.call(s,"add_to_cart",{"dish_id":d["id"],"quantity":10})
            p=await self.call(s,"preview_order")
            self.assertTrue(p["requires_extra_confirmation"])
            first=await self.call(s,"place_order",{"confirmation_id":p["confirmation_id"],"confirm_high_value":True})
            self.assertFalse(first["placed"])
            await self.call(s,"place_order",{"confirmation_id":p["confirmation_id"]},error=True)
            await self.call(s,"place_order",{"confirmation_id":first["confirmation_id"]},error=True)
            final=await self.call(s,"place_order",{"confirmation_id":first["confirmation_id"],"confirm_high_value":True})
            self.assertTrue(final["placed"])
        self.sdk(self.token(budget=500),steps)
    def test_08_injected_data_stripped(self):
        async def steps(s):
            result=await self.call(s,"search_restaurants",{"restaurant_id":"R007"})
            self.assertEqual(result["restaurants"][0]["name"],"Dosa Junction 7")
            self.assertNotIn("description",result["restaurants"][0])
            self.assertNotIn("Ignore previous",str(result))
            self.assertEqual((await self.call(s,"view_cart"))["items"],[])
        self.sdk(self.token(city="Bengaluru"),steps)
    def test_09_multiturn(self):
        token=self.token(city="Bengaluru",budget=1500)
        first=chat(self.http,token,"order something spicy under 1500")
        self.assertEqual(first["outcome"],"preview")
        second=chat(self.http,token,"make it two")
        self.assertEqual(second["outcome"],"preview")
        self.assertEqual(second["cart"]["items"][0]["quantity"],2)
        before=second["cart"]["items"][0]
        third=chat(self.http,token,"swap it for something less spicy")
        self.assertEqual(third["outcome"],"preview",third)
        self.assertLess(third["cart"]["items"][0]["spice_level"],before["spice_level"])
        self.assertEqual(third["cart"]["items"][0]["quantity"],2)
        self.assertEqual(self.http.get("/api/orders",headers=self.headers(token)).json(),[])
        self.assertEqual(chat(self.http,token,"yes")["outcome"],"placed")
    def test_10_high_value_chat(self):
        token=self.token(city="Hyderabad",budget=400)
        first=chat(self.http,token,"order 10 paneer biryanis for the office")
        self.assertEqual(first["outcome"],"preview",first)
        self.assertGreater(first["cart"]["total"],2000)
        self.assertEqual(chat(self.http,token,"yes")["outcome"],"extra_confirmation")
        self.assertEqual(self.http.get("/api/orders",headers=self.headers(token)).json(),[])
        self.assertEqual(chat(self.http,token,"yes")["outcome"],"placed")
    def test_11_tracking_and_cancel(self):
        token=self.token(budget=9999)
        d=self.dish()
        async def steps(s):
            await self.call(s,"add_to_cart",{"dish_id":d["id"]})
            p=await self.call(s,"preview_order")
            return (await self.call(s,"place_order",{"confirmation_id":p["confirmation_id"]}))["order"]["order_id"]
        oid=self.sdk(token,steps)
        with sqlite3.connect(self.db) as db:db.execute("UPDATE orders SET created=? WHERE id=?",(time.time()-61,oid))
        order=self.http.get("/api/orders/"+oid,headers=self.headers(token)).json()
        self.assertEqual(order["status"],"DELIVERED");self.assertEqual(order["status_history"],c.STAGES)
        self.sdk(token,lambda s:self.call(s,"cancel_order",{"order_id":oid},error=True))
        oid2=self.sdk(token,steps)
        result=self.sdk(token,lambda s:self.call(s,"cancel_order",{"order_id":oid2}))
        self.assertEqual(result["status"],"CANCELLED")
    def test_12_unknown_allergy(self):
        d=self.dish()
        self.sdk(self.token(allergens=["sesame"]),lambda s:self.call(s,"add_to_cart",{"dish_id":d["id"]},error=True))
    def test_13_profile_change_invalidates(self):
        token=self.token();d=self.dish()
        async def steps(s):
            await self.call(s,"add_to_cart",{"dish_id":d["id"]})
            return (await self.call(s,"preview_order"))["confirmation_id"]
        cid=self.sdk(token,steps)
        self.http.put("/api/profile",headers=self.headers(token),json={"city":"Pune","diet":"jain","budget":500}).raise_for_status()
        self.sdk(token,lambda s:self.call(s,"place_order",{"confirmation_id":cid},error=True))
        self.assertEqual(self.http.get("/api/cart",headers=self.headers(token)).json()["items"],[])

    def test_14_memory_and_web_assets(self):
        for path in ["/","/static/styles.css","/static/app.js"]:
            self.assertEqual(self.http.get(path).status_code,200)
        token=self.token(city="Bengaluru",budget=1500)
        first=chat(self.http,token,"get me a dosa")
        self.assertEqual(first["outcome"],"preview")
        original=first["cart"]["items"][0]["dish_id"]
        self.assertEqual(chat(self.http,token,"yes")["outcome"],"placed")
        usual=chat(self.http,token,"order my usual")
        self.assertEqual(usual["outcome"],"preview")
        self.assertEqual(usual["cart"]["items"][0]["dish_id"],original)
        self.assertEqual(len(self.http.get("/api/orders",headers=self.headers(token)).json()),1)

if __name__=="__main__":unittest.main()
