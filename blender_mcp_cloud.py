
"""
Blender MCP Cloud Server (Streamable HTTP + WebSocket + API REST)
=================================================================
Versão completa e pronta para deploy no Render.
- Endpoint MCP (Claude): https://blender-nexus-mcp.onrender.com/mcp
- Endpoint WebSocket (Editor 3D): wss://blender-nexus-mcp.onrender.com/ws
"""

from contextlib import asynccontextmanager
import json
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings

# ==============================================================================
# ESTADO DA CENA NA NUVEM
# ==============================================================================
cloud_scene: Dict[str, Any] = {
    "objects": [],
    "render_engine": "BLENDER_EEVEE_NEXT",
    "frame_current": 1,
}

# Lista de clientes WebSocket conectados (ex: blender_studio.html)
connected_clients: List[WebSocket] = []

# Instância do servidor MCP
# - stateless_http=True evita erros de sessão no modo serverless/Render
# - streamable_http_path="/mcp" casa exatamente com POST/GET /mcp
# - enable_dns_rebinding_protection=False evita o erro 421 no Render
mcp = FastMCP(
    "Blender MCP Cloud",
    stateless_http=True,
    streamable_http_path="/mcp",
    transport_security=TransportSecuritySettings(
        enable_dns_rebinding_protection=False
    ),
)


async def broadcast(payload: Dict[str, Any]) -> None:
    """Envia um comando em tempo real para todos os clientes WebSocket conectados."""
    dead: List[WebSocket] = []
    message = json.dumps(payload)
    for ws in connected_clients:
        try:
            await ws.send_text(message)
        except Exception:
            dead.append(ws)
    for ws in dead:
        if ws in connected_clients:
            connected_clients.remove(ws)


# ==============================================================================
# FERRAMENTAS MCP EXPOSTAS PARA O CLAUDE
# ==============================================================================
@mcp.tool()
async def get_scene_info() -> Dict[str, Any]:
    """Retorna todos os objetos e o estado atual da cena na nuvem."""
    return cloud_scene


@mcp.tool()
async def create_primitive(
    kind: str = "cube",
    name: Optional[str] = None,
    location: List[float] = [0.0, 0.5, 0.0],
    rotation: List[float] = [0.0, 0.0, 0.0],
    scale: List[float] = [1.0, 1.0, 1.0],
    color: Optional[List[float]] = None,
) -> Dict[str, Any]:
    """
    Cria uma primitiva 3D na cena.
    Opções de kind: cube, sphere, icosahedron, dodecahedron, octahedron,
    tetrahedron, cylinder, cone, torus, knot, ring, plane.
    """
    obj_name = name or f"{kind.capitalize()}_{len(cloud_scene['objects']) + 1}"
    obj = {
        "name": obj_name,
        "kind": kind,
        "type": "MESH",
        "location": location,
        "rotation": rotation,
        "scale": scale,
        "color": color or [0.8, 0.8, 0.8, 1.0],
    }
    cloud_scene["objects"].append(obj)
    await broadcast({"command": "create_primitive", "params": obj})
    return {"status": "created", "object": obj}


@mcp.tool()
async def transform_object(
    name: str,
    location: Optional[List[float]] = None,
    rotation: Optional[List[float]] = None,
    scale: Optional[List[float]] = None,
) -> Dict[str, Any]:
    """Move, rotaciona (em graus) ou escala um objeto existente pelo nome."""
    params: Dict[str, Any] = {"name": name}
    if location is not None:
        params["location"] = location
    if rotation is not None:
        params["rotation"] = rotation
    if scale is not None:
        params["scale"] = scale

    for obj in cloud_scene["objects"]:
        if obj["name"] == name:
            obj.update(params)
            break

    await broadcast({"command": "transform_object", "params": params})
    return {"status": "transformed", "params": params}


@mcp.tool()
async def apply_modifier(
    name: str,
    modifier: str,
) -> Dict[str, Any]:
    """
    Aplica um modificador ao objeto.
    Opções: subdivide, smooth, mirror_x, mirror_z, array_x,
    array_circle, flatten, stretch, ground, reset.
    """
    params = {"name": name, "modifier": modifier}
    await broadcast({"command": "apply_modifier", "params": params})
    return {"status": "modifier_applied", "params": params}


@mcp.tool()
async def create_material(
    assign_to: str,
    base_color: Optional[List[float]] = None,
    emissive: Optional[List[float]] = None,
    metallic: Optional[float] = None,
    roughness: Optional[float] = None,
    opacity: Optional[float] = None,
    wireframe: Optional[bool] = None,
    preset: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Aplica material PBR (Principled BSDF) em um objeto da cena.
    Presets disponíveis: gold, chrome, glass, neon, matte.
    """
    params: Dict[str, Any] = {"assign_to": assign_to}
    if base_color is not None:
        params["base_color"] = base_color
    if emissive is not None:
        params["emissive"] = emissive
    if metallic is not None:
        params["metallic"] = metallic
    if roughness is not None:
        params["roughness"] = roughness
    if opacity is not None:
        params["opacity"] = opacity
    if wireframe is not None:
        params["wireframe"] = wireframe
    if preset is not None:
        params["preset"] = preset

    await broadcast({"command": "create_material", "params": params})
    return {"status": "material_sent", "params": params}


@mcp.tool()
async def add_light(
    light_type: str = "point",
    location: List[float] = [2.0, 3.0, 2.0],
) -> Dict[str, Any]:
    """Adiciona uma luz na cena."""
    params = {"light_type": light_type, "location": location}
    await broadcast({"command": "add_light", "params": params})
    return {"status": "light_added", "params": params}


@mcp.tool()
async def delete_object(name: str) -> Dict[str, Any]:
    """Remove um objeto da cena pelo nome."""
    cloud_scene["objects"] = [o for o in cloud_scene["objects"] if o["name"] != name]
    await broadcast({"command": "delete_object", "params": {"name": name}})
    return {"status": "deleted", "name": name}


@mcp.tool()
async def clear_scene() -> Dict[str, Any]:
    """Remove todos os objetos da cena."""
    cloud_scene["objects"] = []
    await broadcast({"command": "clear_scene", "params": {}})
    return {"status": "scene_cleared"}


# ==============================================================================
# INICIALIZAÇÃO DO FASTAPI + STREAMABLE HTTP (/mcp) + WEBSOCKET (/ws)
# ==============================================================================
@asynccontextmanager
async def lifespan(app: FastAPI):
    async with mcp.session_manager.run():
        yield


app = FastAPI(title="Blender MCP Cloud", lifespan=lifespan)

# Libera CORS para o Claude Web/Mobile e para o blender_studio.html
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/")
async def root():
    return {
        "status": "online",
        "service": "Blender MCP Cloud",
        "mcp_endpoint": "/mcp",
        "ws_endpoint": "/ws",
        "objects_count": len(cloud_scene["objects"]),
    }


@app.websocket("/ws")
async def websocket_endpoint(ws: WebSocket):
    await ws.accept()
    connected_clients.append(ws)
    try:
        while True:
            raw = await ws.receive_text()
            try:
                data = json.loads(raw)
                await broadcast(data)
            except Exception:
                pass
    except WebSocketDisconnect:
        if ws in connected_clients:
            connected_clients.remove(ws)


# Registra as rotas do FastMCP (/mcp) diretamente no app principal
streamable_app = mcp.streamable_http_app()
app.routes.extend(streamable_app.routes)
