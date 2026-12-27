
"""
Blender MCP Cloud Server (Streamable HTTP + SSE + WebSocket + API REST)
=======================================================================
Compatível com:
- Claude Mobile / Claude.ai (via URL HTTPS /mcp ou /sse)
- Blender Studio Web Mobile (via WebSocket wss://.../ws)

Dependências (requirements.txt):
  fastapi
  uvicorn[standard]
  mcp<2
  websockets
"""

import json
import os
from typing import Any, Dict, List, Optional
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from mcp.server.fastmcp import FastMCP

app = FastAPI(title="Blender MCP Cloud Server")

# Libera acesso do Claude e do celular / editor web em qualquer domínio
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["Mcp-Session-Id"],
)

# Estado da cena na nuvem
cloud_scene: Dict[str, Any] = {
    "objects": [],
    "render_engine": "BLENDER_EEVEE_NEXT",
    "frame_current": 1,
}

# Clientes WebSocket conectados
connected_clients: List[WebSocket] = []

# Instância do servidor MCP
mcp = FastMCP("Blender MCP Cloud")


async def broadcast(payload: Dict[str, Any]) -> None:
    """Envia o comando em tempo real para todos os clientes conectados."""
    dead = []
    message = json.dumps(payload)
    for ws in connected_clients:
        try:
            await ws.send_text(message)
        except Exception:
            dead.append(ws)
    for ws in dead:
        connected_clients.remove(ws)


# ==============================================================================
# FERRAMENTAS MCP
# ==============================================================================
@mcp.tool()
async def get_scene_info() -> Dict[str, Any]:
    """Retorna todos os objetos e estado atual da cena na nuvem."""
    return cloud_scene


@mcp.tool()
async def create_primitive(
    kind: str = "cube",
    name: Optional[str] = None,
    location: List[float] = [0.0, 0.5, 0.0],
    color: Optional[List[float]] = None,
) -> Dict[str, Any]:
    """Cria uma primitiva 3D (cube, sphere, icosahedron, cylinder, torus, cone, plane, knot)."""
    obj_name = name or f"{kind.capitalize()}_{len(cloud_scene['objects']) + 1}"
    obj = {
        "name": obj_name,
        "kind": kind,
        "type": "MESH",
        "location": location,
        "color": color or [0.8, 0.8, 0.8, 1.0],
    }
    cloud_scene["objects"].append(obj)
    await broadcast({"command": "create_primitive", "params": obj})
    return {"status": "created", "object": obj}


@mcp.tool()
async def create_material(
    assign_to: str,
    base_color: List[float] = [1.0, 0.5, 0.0, 1.0],
    metallic: float = 0.0,
    roughness: float = 0.4,
) -> Dict[str, Any]:
    """Aplica material PBR (Principled BSDF) em um objeto da cena."""
    params = {
        "assign_to": assign_to,
        "base_color": base_color,
        "metallic": metallic,
        "roughness": roughness,
    }
    await broadcast({"command": "create_material", "params": params})
    return {"status": "material_sent", "params": params}


@mcp.tool()
async def delete_object(name: str) -> Dict[str, Any]:
    """Remove um objeto da cena pelo nome."""
    cloud_scene["objects"] = [o for o in cloud_scene["objects"] if o["name"] != name]
    await broadcast({"command": "delete_object", "params": {"name": name}})
    return {"status": "deleted", "name": name}


@mcp.tool()
async def execute_command(command: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Envia qualquer comando customizado para o Blender Studio Mobile ou Blender Desktop."""
    payload = {"command": command, "params": params or {}}
    await broadcast(payload)
    return {"status": "broadcasted", "payload": payload}


# ==============================================================================
# ROTAS HTTP & WEBSOCKET
# ==============================================================================
@app.get("/")
async def health():
    return {
        "status": "online",
        "service": "Blender MCP Cloud",
        "connected_clients": len(connected_clients),
        "mcp_streamable_http_url": "/mcp",
        "mcp_sse_url": "/sse",
        "websocket_url": "/ws",
    }


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    await websocket.accept()
    connected_clients.append(websocket)
    try:
        while True:
            data = await websocket.receive_text()
            payload = json.loads(data)
            await broadcast(payload)
            await websocket.send_text(json.dumps({"status": "ok", "echo": payload}))
    except WebSocketDisconnect:
        if websocket in connected_clients:
            connected_clients.remove(websocket)


# Monta o endpoint Streamable HTTP (padrão mais recente do Claude) se disponível
if hasattr(mcp, "streamable_http_app"):
    app.mount("/mcp", mcp.streamable_http_app())

# Monta também o endpoint SSE clássico em /sse e /messages
app.mount("/", mcp.sse_app())

if __name__ == "__main__":
    import uvicorn

    port = int(os.environ.get("PORT", 8000))
    uvicorn.run(app, host="0.0.0.0", port=port)
