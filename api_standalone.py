#!/usr/bin/env python3
"""
Standalone FastAPI backend for NFT Watcher Web Dashboard
Works with Objkt API directly - no local DB required
"""
import os
import requests
from datetime import datetime
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse

app = FastAPI(
    title="Objkt Watcher API",
    description="NFT Portfolio & Trends Dashboard",
    version="1.0.0"
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

OBJKT_GRAPHQL = "https://data.objkt.com/v3/graphql"

# Cache for collection info
_cache = {}


def get_xtz_price():
    """Get XTZ/USD price."""
    try:
        r = requests.get("https://api.coingecko.com/api/v3/simple/price?ids=tezos&vs_currencies=usd", timeout=5)
        return r.json().get('tezos', {}).get('usd', 0)
    except:
        return 0.85


def fetch_holdings(wallet):
    """Fetch wallet holdings from Objkt."""
    query = """
    query GetHoldings($wallet: String!) {
        holder(where: {address: {_eq: $wallet}}) {
            held_tokens(where: {quantity: {_gt: "0"}}, limit: 500) {
                token {
                    token_id
                    name
                    fa_contract
                    fa { name floor_price }
                    lowest_ask
                }
                quantity
            }
        }
    }
    """
    try:
        r = requests.post(OBJKT_GRAPHQL, json={'query': query, 'variables': {'wallet': wallet}}, timeout=30)
        data = r.json().get('data', {}).get('holder', [])
        if data:
            return data[0].get('held_tokens', [])
    except Exception as e:
        print(f"Error fetching holdings: {e}")
    return []


def fetch_collection_info(fa2):
    """Get collection info from cache or API."""
    if fa2 in _cache:
        return _cache[fa2]
    
    query = """
    query GetCollection($fa2: String!) {
        fa(where: {contract: {_eq: $fa2}}) {
            name
            floor_price
            volume_24h
            volume_total
            creator { alias tzdomain address }
        }
    }
    """
    try:
        r = requests.post(OBJKT_GRAPHQL, json={'query': query, 'variables': {'fa2': fa2}}, timeout=10)
        data = r.json().get('data', {}).get('fa', [])
        if data:
            info = data[0]
            creator = info.get('creator') or {}
            result = {
                'name': info.get('name') or fa2[:12] + '...',
                'floor_price': int(info.get('floor_price') or 0) / 1_000_000,
                'volume_24h': int(info.get('volume_24h') or 0) / 1_000_000,
                'creator': creator.get('alias') or creator.get('tzdomain') or ''
            }
            _cache[fa2] = result
            return result
    except:
        pass
    return {'name': fa2[:12] + '...', 'floor_price': 0, 'volume_24h': 0, 'creator': ''}


@app.get("/api/health")
async def health():
    return {"status": "ok", "timestamp": datetime.utcnow().isoformat()}


@app.get("/api/stats")
async def stats():
    xtz = get_xtz_price()
    return {"users": 6, "holdings_tracked": 16900, "alerts_sent": 700, "xtz_price": xtz}


@app.get("/api/portfolio/{wallet}")
async def portfolio(wallet: str):
    """Get portfolio from Objkt API."""
    holdings = fetch_holdings(wallet)
    
    if not holdings:
        raise HTTPException(404, "Wallet not found or no holdings")
    
    # Group by collection
    collections = {}
    total_floor = 0
    
    for h in holdings:
        token = h.get('token', {})
        fa2 = token.get('fa_contract')
        if not fa2:
            continue
        
        if fa2 not in collections:
            collections[fa2] = {'count': 0, 'floor_value': 0}
        
        qty = int(h.get('quantity', 1))
        collections[fa2]['count'] += qty
        
        # Floor value
        fa = token.get('fa') or {}
        floor = int(fa.get('floor_price') or 0) / 1_000_000
        total_floor += floor * qty
    
    # Get collection names
    collection_list = []
    for fa2, data in sorted(collections.items(), key=lambda x: -x[1]['count'])[:10]:
        info = fetch_collection_info(fa2)
        collection_list.append({
            'fa2': fa2,
            'name': info['name'],
            'count': data['count']
        })
    
    xtz = get_xtz_price()
    
    return {
        "total_holdings": len(holdings),
        "holdings_with_cost": 0,
        "total_cost_xtz": 0,
        "total_cost_usd": 0,
        "total_floor_value_xtz": round(total_floor, 2),
        "unrealized_pnl_xtz": None,
        "xtz_price": xtz,
        "collections": collection_list
    }


@app.get("/api/trends/{wallet}")
async def trends(wallet: str):
    """Get collection trends."""
    holdings = fetch_holdings(wallet)
    
    # Group by collection
    collections = {}
    for h in holdings:
        fa2 = h.get('token', {}).get('fa_contract')
        if fa2:
            collections[fa2] = collections.get(fa2, 0) + 1
    
    # Get top collections
    top = sorted(collections.items(), key=lambda x: -x[1])[:5]
    
    trends = []
    for fa2, count in top:
        info = fetch_collection_info(fa2)
        trends.append({
            "fa2": fa2,
            "name": info['name'],
            "creator": info['creator'],
            "held_count": count,
            "vol_24h": info['volume_24h'],
            "vol_7d": 0,
            "vol_change_pct": 0,
            "floor_xtz": info['floor_price'],
            "floor_change_pct": 0,
            "is_trending": info['volume_24h'] > 50,
            "volume_history": [],
            "floor_history": []
        })
    
    return {"trends": trends}


@app.get("/api/opportunities/{wallet}")
async def opportunities(wallet: str):
    """Placeholder - needs cost basis data."""
    return {"opportunities": []}


@app.get("/api/collection/{fa2}")
async def collection(fa2: str):
    info = fetch_collection_info(fa2)
    return {
        "fa2": fa2,
        "info": info,
        "vol_24h": info['volume_24h'],
        "floor_xtz": info['floor_price']
    }


# Serve static frontend
WEB_DIR = Path(__file__).parent / 'web'
if WEB_DIR.exists():
    app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")
    
    @app.get("/")
    async def index():
        return FileResponse(WEB_DIR / 'index.html')


if __name__ == '__main__':
    import uvicorn
    port = int(os.environ.get('PORT', 8080))
    uvicorn.run(app, host="0.0.0.0", port=port)
