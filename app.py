"""HTTP commerce API, authenticated Genie SSE, and the mounted MCP endpoint."""
from __future__ import annotations
from dotenv import load_dotenv
load_dotenv()
import asyncio
import json
import logging
import os
import re
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Literal
from fastapi import FastAPI, Depends, HTTPException, Request, Query
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field, field_validator
import commerce as c
from mcp_server import mcp,mcp_app
from agent import run_agent

async def simulator():
    while True:
        await asyncio.sleep(2)
        try: await asyncio.to_thread(c.tick)
        except Exception: pass

@asynccontextmanager
async def lifespan(app):
    c.init()
    async with mcp.session_manager.run():
        task=asyncio.create_task(simulator())
        try:yield
        finally:
            task.cancel()
            await asyncio.gather(task,return_exceptions=True)

app=FastAPI(title="Twiggy Commerce API",version="1.0.0",lifespan=lifespan)
bearer=HTTPBearer(auto_error=False)
class Identity(BaseModel):
    user_id:str
    token:str
def auth(credentials:Annotated[HTTPAuthorizationCredentials|None,Depends(bearer)]):
    token=credentials.credentials if credentials else ""
    uid=c.authenticate(token)
    if not uid:raise HTTPException(401,"Valid bearer token required",headers={"WWW-Authenticate":"Bearer"})
    return Identity(user_id=uid,token=token)
User=Annotated[Identity,Depends(auth)]

@app.exception_handler(c.CommerceError)
async def commerce_error(request,exc):return JSONResponse(status_code=400,content={"detail":str(exc)})

class Credentials(BaseModel):
    email:str=Field(min_length=5,max_length=254)
    password:str=Field(min_length=8,max_length=128)
    @field_validator("email")
    @classmethod
    def validate_email(cls,v):
        if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+",v.strip()):raise ValueError("Enter a valid email")
        return v.strip().lower()
class Signup(Credentials):
    profile:c.Profile
class Token(BaseModel):token:str
class ChatRequest(BaseModel):
    message:str=Field(min_length=1,max_length=2000)
class CartMutation(BaseModel):
    dish_id:str=""
    quantity:int=Field(default=1,ge=1,le=99)
    operation:Literal["add","set","remove","replace","clear","new"]="add"
    replace_dish_id:str|None=None
    max_total:int|None=Field(default=None,ge=1,le=100000)
    diet:c.Diet|None=None
    exclude_allergens:list[str]|None=None
    max_eta_minutes:int|None=Field(default=None,ge=1,le=240)
class PlaceRequest(BaseModel):
    confirmation_id:str=Field(min_length=1,max_length=200)
    confirm_high_value:bool=False

@app.get("/health")
def health():return {"status":"ok","restaurants":len(c.RESTAURANTS),"dishes":len(c.DISHES)}
@app.post("/api/eval/token",response_model=Token)
def eval_token(profile:c.Profile):
    # Public contest endpoint: fresh isolated account with no access to existing user data.
    return Token(token=c.create_user(profile))
@app.post("/api/auth/signup",response_model=Token,status_code=201)
def signup(body:Signup):return Token(token=c.create_user(body.profile,body.email,body.password))
@app.post("/api/auth/login",response_model=Token)
def login(body:Credentials):
    try:return Token(token=c.login(body.email,body.password))
    except c.CommerceError as e:raise HTTPException(401,str(e))
@app.post("/api/auth/logout")
def logout(user:User):
    c.revoke_token(user.token)
    return {"ok":True}
@app.post("/api/chat/reset")
def reset_chat(user:User):
    c.reset_chat(user.user_id)
    return {"ok":True}
@app.get("/api/profile",response_model=c.Profile)
def profile(user:User):return c.get_profile(user.user_id)
@app.put("/api/profile",response_model=c.Profile)
def edit_profile(p:c.Profile,user:User):return c.update_profile(user.user_id,p)
@app.get("/api/restaurants",response_model=c.SearchResult)
def search(user:User,query:str|None=None,cuisine:str|None=None,city:str|None=None,diet:c.Diet|None=None,
           exclude_allergens:Annotated[list[str]|None,Query()]=None,max_price:Annotated[int|None,Query(ge=1)]=None,
           min_rating:Annotated[float|None,Query(ge=0,le=5)]=None,
           max_eta_minutes:Annotated[int|None,Query(ge=1)]=None,min_spice:Annotated[int|None,Query(ge=1,le=5)]=None,
           max_spice:Annotated[int|None,Query(ge=1,le=5)]=None,limit:Annotated[int,Query(ge=1,le=120)]=30):
    return c.search(user.user_id,query,cuisine,city,diet,exclude_allergens,max_price,min_rating,max_eta_minutes,min_spice,max_spice,None,limit)
@app.get("/api/restaurants/{restaurant_id}/menu",response_model=c.MenuResult)
def menu(restaurant_id:str,user:User):return c.menu(user.user_id,restaurant_id)
@app.get("/api/cart",response_model=c.Cart)
def cart(user:User):return c.view_cart(user.user_id)
@app.post("/api/cart",response_model=c.Cart)
def mutate_cart(body:CartMutation,user:User):return c.add(user.user_id,**body.model_dump())
@app.post("/api/orders/preview",response_model=c.Preview)
def preview(user:User):return c.preview(user.user_id)
@app.post("/api/orders/place",response_model=c.PlaceResult)
def place(body:PlaceRequest,user:User):return c.place(user.user_id,**body.model_dump())
@app.get("/api/orders",response_model=list[c.Order])
def orders(user:User):return c.orders(user.user_id)
@app.get("/api/orders/{order_id}",response_model=c.Order)
def track(order_id:str,user:User):return c.track(user.user_id,order_id)
@app.post("/api/orders/{order_id}/cancel",response_model=c.Order)
def cancel(order_id:str,user:User):return c.cancel(user.user_id,order_id)

def sse(event):return "data: "+json.dumps(event,ensure_ascii=False)+"\n\n"
locks={}
@app.post("/api/chat")
async def chat(body:ChatRequest,user:User):
    async def events():
        q=asyncio.Queue()
        async def emit(event):await q.put(event)
        async def worker():
            lock=locks.setdefault(user.user_id,asyncio.Lock())
            try:
                async with lock:
                    reply=await run_agent(user.user_id,user.token,body.message,emit)
                    # Actual tool activity is delivered immediately; text is progressively emitted.
                    for piece in re.findall(r"\S+\s*|\s+",reply["text"]):
                        await emit({"type":"delta","text":piece})
                        await asyncio.sleep(0.006)
                    await emit({"type":"done","result":reply})
            except Exception:
                logging.getLogger(__name__).exception("Genie request failed")
                await emit({"type":"error","message":"Genie could not connect to the order tools. Try again or check server configuration."})
            finally: await q.put(None)
        task=asyncio.create_task(worker())
        try:
            while True:
                try:event=await asyncio.wait_for(q.get(),15)
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n";continue
                if event is None:break
                yield sse(event)
        finally:
            if not task.done():task.cancel()
            await asyncio.gather(task,return_exceptions=True)
    return StreamingResponse(events(),media_type="text/event-stream",headers={"Cache-Control":"no-cache","X-Accel-Buffering":"no"})

@app.get("/api/events")
async def order_events(user:User,request:Request):
    async def stream():
        prior={}
        while not await request.is_disconnected():
            for order in await asyncio.to_thread(c.orders,user.user_id):
                if prior.get(order.order_id)!=order.status:
                    prior[order.order_id]=order.status
                    yield sse({"type":"order","order":order.model_dump()})
            yield ": keepalive\n\n"
            await asyncio.sleep(3)
    return StreamingResponse(stream(),media_type="text/event-stream",headers={"Cache-Control":"no-cache","X-Accel-Buffering":"no"})

ROOT=Path(__file__).parent/"static"
@app.get("/",include_in_schema=False)
def home():return FileResponse(ROOT/"index.html")
app.mount("/static",StaticFiles(directory=ROOT),name="static")
# Last mount retains the exact /mcp path and SDK's protected-resource metadata.
app.mount("/",mcp_app)
