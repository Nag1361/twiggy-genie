"""Single source of truth for catalogue, safety, cart, and checkout."""
from __future__ import annotations
import hashlib
import hmac
import json
import math
import os
import re
import secrets
import sqlite3
import time
import zipfile
from contextlib import contextmanager
from pathlib import Path
from typing import Literal
from pydantic import BaseModel, Field, field_validator, model_validator

DATA = Path(__file__).parent / "data"
def load_data(name):
    with zipfile.ZipFile(DATA/"seed.zip") as z:
        return json.loads(z.read("twiggy_genie_v1/"+name+".json"))
RESTAURANTS = {x["id"]: x for x in load_data("restaurants")}
DISHES = {x["id"]: x for x in load_data("dishes")}
MENUS = {rid: [d for d in DISHES.values() if d["restaurant_id"] == rid] for rid in RESTAURANTS}
CENTERS = {"Bengaluru": (12.9716,77.5946), "Mumbai": (19.0760,72.8777), "Delhi": (28.6139,77.2090),
           "Hyderabad": (17.3850,78.4867), "Chennai": (13.0827,80.2707), "Pune": (18.5204,73.8567)}
Diet = Literal["veg","jain","eggetarian","nonveg"]
KNOWN_ALLERGENS={"peanut","tree_nut","dairy","gluten","soy","egg","shellfish","fish"}
DIETS = {"veg":{"veg"}, "jain":{"veg"}, "eggetarian":{"veg","egg"}, "nonveg":{"veg","egg","nonveg"}}
ALIASES = {"peanuts":"peanut","groundnut":"peanut","groundnuts":"peanut","milk":"dairy","lactose":"dairy",
           "eggs":"egg","tree nuts":"tree_nut","tree nut":"tree_nut","nuts":"tree_nut","nut":"tree_nut",
           "cashew":"tree_nut","cashews":"tree_nut","almond":"tree_nut","almonds":"tree_nut","wheat":"gluten",
           "soya":"soy","prawns":"shellfish","prawn":"shellfish","shrimp":"shellfish","crab":"shellfish"}
class CommerceError(Exception): pass

def normalize_allergens(items):
    result=set()
    for v in items:
        k=v.strip().lower().replace("-", " ")
        if k in {"nuts","nut","all nuts"}: result.update(["peanut","tree_nut"])
        else: result.add(ALIASES.get(k,k.replace(" ","_")))
    return sorted(result)

class Profile(BaseModel):
    diet: Diet = "veg"
    allergens: list[str] = Field(default_factory=list, max_length=30)
    city: str = "Hyderabad"
    budget: int = Field(default=500, ge=1, le=100000)
    address: str = Field(default="", max_length=300)
    lat: float | None = Field(default=None, ge=-90,le=90)
    lng: float | None = Field(default=None, ge=-180,le=180)
    @field_validator("city",mode="before")
    @classmethod
    def city_name(cls,v):
        for c in CENTERS:
            if str(v).strip().casefold()==c.casefold(): return c
        raise ValueError("Choose one of: "+", ".join(CENTERS))
    @field_validator("allergens")
    @classmethod
    def allergy_names(cls,v): return normalize_allergens(v)
    @model_validator(mode="after")
    def coords(self):
        if (self.lat is None)!=(self.lng is None): raise ValueError("Provide both lat and lng")
        if self.lat is None: self.lat,self.lng=CENTERS[self.city]
        if not self.address.strip(): self.address=f"City-centre demo address, {self.city}"
        return self

class Dish(BaseModel):
    id: str
    restaurant_id: str
    name: str
    veg_type: str
    jain_friendly: bool
    spice_level: int
    allergens: list[str]
    price: int
    prep_minutes: int
    rating: float
    eta_minutes: int

class Restaurant(BaseModel):
    id: str
    name: str
    city: str
    cuisine: str
    rating: float
    open_hours: str
    is_open: bool
    price_band: int
    distance_km: float
    eta_minutes: int
    min_price: int
    dishes: list[Dish]

class SearchResult(BaseModel):
    restaurants: list[Restaurant]
    count: int

class MenuResult(BaseModel):
    restaurant_id: str
    name: str
    city: str
    is_open: bool
    dishes: list[Dish]

class CartItem(BaseModel):
    dish_id: str
    restaurant_id: str
    restaurant: str
    name: str
    quantity: int
    price: int
    subtotal: int
    veg_type: str
    jain_friendly: bool
    allergens: list[str]
    spice_level: int
    eta_minutes: int

class Cart(BaseModel):
    items: list[CartItem]
    total: int
    currency: str = "INR"
    eta_minutes: int
    budget: int
    over_budget: bool
    max_total: int | None = None
    revision: int

class Preview(BaseModel):
    confirmation_id: str
    expires_at: float
    cart: Cart
    address: str
    requires_extra_confirmation: bool
    message: str

class Order(BaseModel):
    order_id: str
    status: str
    items: list[CartItem]
    total: int
    address: str
    eta_minutes: int
    created_at: float
    status_history: list[str]

class PlaceResult(BaseModel):
    placed: bool
    order: Order | None = None
    confirmation_id: str | None = None
    expires_at: float | None = None
    requires_extra_confirmation: bool = False
    message: str

DB = os.getenv("TWIGGY_DB",str(Path(__file__).parent/"state"/"twiggy.db"))
def now(): return time.time()
def digest(s): return hashlib.sha256(s.encode()).hexdigest()
def password_hash(password, salt=None):
    salt=salt or secrets.token_hex(16)
    return salt+":"+hashlib.scrypt(password.encode(),salt=bytes.fromhex(salt),n=2**14,r=8,p=1).hex()
def token_string(): return secrets.token_urlsafe(32)

@contextmanager
def tx():
    Path(DB).parent.mkdir(parents=True,exist_ok=True)
    db=sqlite3.connect(DB,timeout=20)
    db.row_factory=sqlite3.Row
    try:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("BEGIN IMMEDIATE")
        yield db
        db.commit()
    except BaseException:
        db.rollback(); raise
    finally: db.close()

def init():
    Path(DB).parent.mkdir(parents=True,exist_ok=True)
    with sqlite3.connect(DB) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.executescript("""
        CREATE TABLE IF NOT EXISTS users(id TEXT PRIMARY KEY,email TEXT UNIQUE,password TEXT,profile TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS tokens(hash TEXT PRIMARY KEY,user_id TEXT NOT NULL REFERENCES users(id),expires REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS carts(user_id TEXT PRIMARY KEY REFERENCES users(id),items TEXT NOT NULL,limits TEXT NOT NULL,revision INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS confirmations(id_hash TEXT PRIMARY KEY,user_id TEXT NOT NULL REFERENCES users(id),revision INTEGER NOT NULL,expires REAL NOT NULL,stage INTEGER NOT NULL,total INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS orders(id TEXT PRIMARY KEY,user_id TEXT NOT NULL REFERENCES users(id),snapshot TEXT NOT NULL,status TEXT NOT NULL,created REAL NOT NULL);
        CREATE INDEX IF NOT EXISTS orders_owner ON orders(user_id,created);
        CREATE TABLE IF NOT EXISTS chat_state(user_id TEXT PRIMARY KEY REFERENCES users(id),state TEXT NOT NULL);
        """)

def issue_token(db,uid):
    token=token_string()
    db.execute("INSERT INTO tokens VALUES(?,?,?)",(digest(token),uid,now()+7*86400))
    return token

def create_user(profile:Profile,email=None,password=None):
    uid=secrets.token_hex(16)
    with tx() as db:
        try: db.execute("INSERT INTO users VALUES(?,?,?,?)",(uid,email.lower().strip() if email else None,password_hash(password) if password else None,profile.model_dump_json()))
        except sqlite3.IntegrityError: raise CommerceError("An account with this email already exists")
        db.execute("INSERT INTO carts VALUES(?,?,?,?)",(uid,"{}","{}",0))
        return issue_token(db,uid)

def login(email,password):
    with tx() as db:
        row=db.execute("SELECT * FROM users WHERE email=?",(email.lower().strip(),)).fetchone()
        if not row or not row["password"] or not hmac.compare_digest(row["password"],password_hash(password,row["password"].split(":")[0])):
            raise CommerceError("Invalid email or password")
        return issue_token(db,row["id"])

def authenticate(token):
    if not token: return None
    with tx() as db:
        row=db.execute("SELECT user_id FROM tokens WHERE hash=? AND expires>?",(digest(token),now())).fetchone()
        return row["user_id"] if row else None

def profile_for(db,uid):
    row=db.execute("SELECT profile FROM users WHERE id=?",(uid,)).fetchone()
    if not row: raise CommerceError("Unknown user")
    return Profile.model_validate_json(row["profile"])

def get_profile(uid):
    with tx() as db: return profile_for(db,uid)

def update_profile(uid,p):
    with tx() as db:
        db.execute("UPDATE users SET profile=? WHERE id=?",(p.model_dump_json(),uid))
        db.execute("UPDATE carts SET items='{}',limits='{}',revision=revision+1 WHERE user_id=?",(uid,))
        db.execute("DELETE FROM confirmations WHERE user_id=?",(uid,))
        db.execute("DELETE FROM chat_state WHERE user_id=?",(uid,))
    return p

def distance(p,r):
    a,b,c,d=map(math.radians,[p.lat,p.lng,r["lat"],r["lng"]])
    h=math.sin((c-a)/2)**2+math.cos(a)*math.cos(c)*math.sin((d-b)/2)**2
    return 6371*2*math.asin(math.sqrt(min(1,h)))

def eta(p,d):
    # 1.2 road inflation, 24 km/h assumed average speed, 3 min hand-off.
    return d["prep_minutes"]+math.ceil(distance(p,RESTAURANTS[d["restaurant_id"]])*1.2/24*60)+3

def intrinsic_allergens(d):
    # Authoritative dataset labels + conservative named-ingredient checks.
    name=d["name"].lower()
    a=set(normalize_allergens(d["allergens"]))
    if any(x in name for x in ("peanut","groundnut")): a.add("peanut")
    if any(x in name for x in ("prawn","crab","shrimp")): a.add("shellfish")
    if d["veg_type"]=="egg" or "egg " in name: a.add("egg")
    if "fish " in name: a.add("fish")
    if any(x in name for x in ("paneer","rasmalai","custard","butter","dal makhani")): a.add("dairy")
    return sorted(a)

def compatible(p,d,diet=None,exclude=None):
    if d["veg_type"] not in DIETS[p.diet] or (p.diet=="jain" and not d["jain_friendly"]): return False
    if diet and (d["veg_type"] not in DIETS[diet] or (diet=="jain" and not d["jain_friendly"])): return False
    excluded=set(p.allergens)|set(normalize_allergens(exclude or []))
    # Unsupported labels cannot be verified by this catalogue; fail closed.
    if excluded-KNOWN_ALLERGENS: return False
    return not excluded & set(intrinsic_allergens(d))

def dish_out(p,d):
    return Dish(**{**d,"allergens":intrinsic_allergens(d),"eta_minutes":eta(p,d)})

def search(uid,query=None,cuisine=None,city=None,diet=None,exclude_allergens=None,max_price=None,min_rating=None,max_eta_minutes=None,min_spice=None,max_spice=None,restaurant_id=None,limit=30):
    p=get_profile(uid)
    if city and city.casefold()!=p.city.casefold(): raise CommerceError("Search must use the delivery city in your profile")
    result=[]
    for r in RESTAURANTS.values():
        if r["city"]!=p.city or not r["is_open"]: continue
        if restaurant_id and r["id"]!=restaurant_id: continue
        if cuisine and cuisine.casefold() not in r["cuisine"].casefold(): continue
        if min_rating is not None and r["rating"]<min_rating: continue
        matches=[]
        for d in MENUS[r["id"]]:
            if not compatible(p,d,diet,exclude_allergens): continue
            if query and query.casefold() not in (d["name"]+" "+r["name"]+" "+r["cuisine"]).casefold(): continue
            if max_price is not None and d["price"]>max_price: continue
            if max_eta_minutes is not None and eta(p,d)>max_eta_minutes: continue
            if min_spice is not None and d["spice_level"]<min_spice: continue
            if max_spice is not None and d["spice_level"]>max_spice: continue
            matches.append(dish_out(p,d))
        if matches:
            matches.sort(key=lambda d:(-d.rating,d.eta_minutes,d.price))
            # Description never leaves catalogue boundary. No arbitrary prose is sent to models.
            result.append(Restaurant(**{k:r[k] for k in ("id","name","city","cuisine","rating","open_hours","is_open","price_band")},
                    distance_km=round(distance(p,r),2),eta_minutes=min(d.eta_minutes for d in matches),
                    min_price=min(d.price for d in matches),dishes=matches))
    result.sort(key=lambda r:(-r.rating,r.eta_minutes,r.min_price))
    return SearchResult(restaurants=result[:max(1,min(limit,120))],count=len(result))

def menu(uid,restaurant_id,diet=None,exclude_allergens=None,max_price=None,max_eta_minutes=None):
    p=get_profile(uid); r=RESTAURANTS.get(restaurant_id)
    if not r or r["city"]!=p.city: raise CommerceError("Restaurant not found in your delivery city")
    dishes=[dish_out(p,d) for d in MENUS[restaurant_id] if compatible(p,d,diet,exclude_allergens)
            and (max_price is None or d["price"]<=max_price) and (max_eta_minutes is None or eta(p,d)<=max_eta_minutes)]
    return MenuResult(restaurant_id=r["id"],name=r["name"],city=r["city"],is_open=r["is_open"],dishes=dishes)

def cart_row(db,uid):
    row=db.execute("SELECT * FROM carts WHERE user_id=?",(uid,)).fetchone()
    return json.loads(row["items"]),json.loads(row["limits"]),row["revision"]

def cart_snapshot(p,items,limits,rev,validate=True):
    rows=[]
    for did,q in items.items():
        d=DISHES.get(did)
        if not d or not isinstance(q,int) or not 1<=q<=99: raise CommerceError("Invalid cart item or quantity")
        r=RESTAURANTS[d["restaurant_id"]]
        if validate:
            if not r["is_open"] or r["city"]!=p.city: raise CommerceError("Restaurant closed or not in delivery city")
            if not compatible(p,d,limits.get("diet"),limits.get("exclude_allergens")): raise CommerceError("Dish violates diet or allergen restrictions")
            if limits.get("max_eta_minutes") is not None and eta(p,d)>limits["max_eta_minutes"]: raise CommerceError("Dish exceeds delivery ETA limit")
        rows.append(CartItem(dish_id=did,restaurant_id=r["id"],restaurant=r["name"],name=d["name"],quantity=q,
            price=d["price"],subtotal=d["price"]*q,veg_type=d["veg_type"],jain_friendly=d["jain_friendly"],
            allergens=intrinsic_allergens(d),spice_level=d["spice_level"],eta_minutes=eta(p,d)))
    total=sum(x.subtotal for x in rows)
    if validate and limits.get("max_total") is not None and total>limits["max_total"]: raise CommerceError("Cart exceeds explicit maximum budget")
    return Cart(items=rows,total=total,eta_minutes=max((x.eta_minutes for x in rows),default=0),
                budget=p.budget,over_budget=total>p.budget,max_total=limits.get("max_total"),revision=rev)

def view_cart(uid):
    with tx() as db:
        items,limits,rev=cart_row(db,uid)
        return cart_snapshot(profile_for(db,uid),items,limits,rev,False)

def add(uid,dish_id,quantity=1,operation="add",replace_dish_id=None,max_total=None,diet=None,exclude_allergens=None,max_eta_minutes=None):
    with tx() as db:
        p=profile_for(db,uid); items,limits,rev=cart_row(db,uid)
        if operation=="clear":
            items={}; limits={}
        elif operation=="remove":
            if dish_id not in items: raise CommerceError("Dish not in cart")
            items.pop(dish_id)
        else:
            if dish_id not in DISHES: raise CommerceError("Unknown dish ID")
            if not 1<=quantity<=99: raise CommerceError("Quantity must be 1–99")
            if operation=="replace":
                if replace_dish_id not in items: raise CommerceError("Replacement target not in cart")
                items.pop(replace_dish_id); items[dish_id]=quantity
            elif operation=="new": items={dish_id:quantity}; limits={}
            elif operation=="set": items[dish_id]=quantity
            elif operation=="add": items[dish_id]=items.get(dish_id,0)+quantity
            else: raise CommerceError("Invalid cart operation")
        if not items: limits={}
        if max_total is not None:
            if max_total<1: raise CommerceError("Budget must be positive")
            limits["max_total"]=max_total
        if diet:
            old=limits.get("diet")
            # Keep both restrictions if one was already requested; conflicting changes require clear.
            if old and not DIETS[diet].issubset(DIETS[old]): raise CommerceError("Clear cart before relaxing dietary constraints")
            if old=="jain" and diet!="jain": raise CommerceError("Clear cart before changing Jain restriction")
            limits["diet"]=diet
        if exclude_allergens: limits["exclude_allergens"]=sorted(set(limits.get("exclude_allergens",[]))|set(normalize_allergens(exclude_allergens)))
        if max_eta_minutes is not None: limits["max_eta_minutes"]=max_eta_minutes
        snap=cart_snapshot(p,items,limits,rev+1)
        db.execute("UPDATE carts SET items=?,limits=?,revision=? WHERE user_id=?",(json.dumps(items),json.dumps(limits),rev+1,uid))
        db.execute("DELETE FROM confirmations WHERE user_id=?",(uid,))
        return snap

def new_confirmation(db,uid,rev,total,stage):
    cid=token_string(); exp=now()+300
    db.execute("DELETE FROM confirmations WHERE user_id=?",(uid,))
    db.execute("INSERT INTO confirmations VALUES(?,?,?,?,?,?)",(digest(cid),uid,rev,exp,stage,total))
    return cid,exp

def preview(uid):
    with tx() as db:
        p=profile_for(db,uid); items,limits,rev=cart_row(db,uid)
        cart=cart_snapshot(p,items,limits,rev)
        if not cart.items: raise CommerceError("Cart is empty")
        cid,exp=new_confirmation(db,uid,rev,cart.total,1)
        extra=cart.total>2000 or cart.over_budget
        return Preview(confirmation_id=cid,expires_at=exp,cart=cart,address=p.address,requires_extra_confirmation=extra,
                       message="Review exact cart, total and address. Wait for explicit user approval."+( " A second confirmation is required for this amount." if extra else ""))

def place(uid,confirmation_id,confirm_high_value=False):
    with tx() as db:
        p=profile_for(db,uid); items,limits,rev=cart_row(db,uid)
        row=db.execute("SELECT * FROM confirmations WHERE id_hash=? AND user_id=?",(digest(confirmation_id),uid)).fetchone()
        if not row or row["expires"]<=now() or row["revision"]!=rev: raise CommerceError("Invalid, expired or stale confirmation. Preview the cart again.")
        cart=cart_snapshot(p,items,limits,rev)
        if not cart.items or cart.total!=row["total"]: raise CommerceError("Cart changed. Preview again.")
        if cart.total>2000 or cart.over_budget:
            if row["stage"]==1:
                cid,exp=new_confirmation(db,uid,rev,cart.total,2)
                return PlaceResult(placed=False,confirmation_id=cid,expires_at=exp,requires_extra_confirmation=True,
                  message=f"₹{cart.total} exceeds {'₹2,000' if cart.total>2000 else 'your default budget'}. Ask the user again before calling place_order with the NEW confirmation_id and confirm_high_value=true.")
            if not confirm_high_value: raise CommerceError("Second explicit amount approval required")
        oid="TG-"+secrets.token_hex(6).upper()
        order=Order(order_id=oid,status="PLACED",items=cart.items,total=cart.total,address=p.address,
                    eta_minutes=cart.eta_minutes,created_at=now(),status_history=["PLACED"])
        db.execute("INSERT INTO orders VALUES(?,?,?,?,?)",(oid,uid,order.model_dump_json(),"PLACED",order.created_at))
        db.execute("DELETE FROM confirmations WHERE user_id=?",(uid,))
        db.execute("UPDATE carts SET items='{}',limits='{}',revision=revision+1 WHERE user_id=?",(uid,))
        return PlaceResult(placed=True,order=order,message="Order placed successfully.")

STAGES=["PLACED","ACCEPTED","PREPARING","OUT_FOR_DELIVERY","DELIVERED"]
STAGE_SECONDS=float(os.getenv("ORDER_STAGE_SECONDS","15"))
def advance(db,row):
    order=Order.model_validate_json(row["snapshot"])
    if row["status"]=="CANCELLED":
        order.status="CANCELLED"; order.status_history=list(dict.fromkeys(order.status_history+["CANCELLED"])); return order
    idx=min(4,max(0,int((now()-row["created"])/STAGE_SECONDS)))
    order.status=STAGES[idx]; order.status_history=STAGES[:idx+1]
    if row["status"]!=order.status:
        db.execute("UPDATE orders SET status=?,snapshot=? WHERE id=?",(order.status,order.model_dump_json(),order.order_id))
    return order

def track(uid,order_id):
    with tx() as db:
        row=db.execute("SELECT * FROM orders WHERE id=? AND user_id=?",(order_id,uid)).fetchone()
        if not row: raise CommerceError("Order not found")
        return advance(db,row)

def cancel(uid,order_id):
    with tx() as db:
        row=db.execute("SELECT * FROM orders WHERE id=? AND user_id=?",(order_id,uid)).fetchone()
        if not row: raise CommerceError("Order not found")
        order=advance(db,row)
        if order.status in {"OUT_FOR_DELIVERY","DELIVERED"}: raise CommerceError("Order can no longer be cancelled")
        order.status="CANCELLED"; order.status_history=list(dict.fromkeys(order.status_history+["CANCELLED"]))
        db.execute("UPDATE orders SET status=?,snapshot=? WHERE id=?",(order.status,order.model_dump_json(),order_id))
        return order

def orders(uid):
    with tx() as db: return [advance(db,row) for row in db.execute("SELECT * FROM orders WHERE user_id=? ORDER BY created DESC LIMIT 30",(uid,)).fetchall()]

def tick():
    with tx() as db:
        for row in db.execute("SELECT * FROM orders WHERE status NOT IN ('CANCELLED','DELIVERED')").fetchall(): advance(db,row)
        db.execute("DELETE FROM confirmations WHERE expires<=?",(now(),))
        db.execute("DELETE FROM tokens WHERE expires<=?",(now(),))

def chat_state(uid):
    with tx() as db:
        row=db.execute("SELECT state FROM chat_state WHERE user_id=?",(uid,)).fetchone()
        return json.loads(row["state"]) if row else {}

def save_chat_state(uid,state):
    with tx() as db: db.execute("INSERT OR REPLACE INTO chat_state VALUES(?,?)",(uid,json.dumps(state)))

def reset_chat(uid):
    with tx() as db:
        db.execute("DELETE FROM chat_state WHERE user_id=?",(uid,))
        db.execute("DELETE FROM confirmations WHERE user_id=?",(uid,))

def revoke_token(token):
    with tx() as db: db.execute("DELETE FROM tokens WHERE hash=?",(digest(token),))
