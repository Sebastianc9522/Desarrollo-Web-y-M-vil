import os
import secrets
import logging
from typing import List, Optional
import httpx
from fastapi import FastAPI, Header, HTTPException, Request
import strawberry
from strawberry.fastapi import GraphQLRouter

logger = logging.getLogger("graphql_gateway")

# Configuración de entornos y secretos compartidos
BACKEND_URL = os.getenv("BACKEND_URL", "http://127.0.0.1:9000")
INTERNAL_GATEWAY_SECRET = os.getenv("INTERNAL_GATEWAY_SECRET", "")

if not INTERNAL_GATEWAY_SECRET:
    logger.warning("INTERNAL_GATEWAY_SECRET no está configurado en el entorno.")

# ==============================================
# Esquema GraphQL: Tipos y Entidades Agregadas
# ==============================================
@strawberry.type
class ItemPedidoAgregado:
    producto_id: str
    nombre: str
    cantidad: int
    precio_unitario: int
    subtotal: int
    categoria: str

@strawberry.type
class ResumenPedidoAgregado:
    id: str
    cliente: str
    monto: int
    estado: str
    fecha: str
    items: List[ItemPedidoAgregado]

@strawberry.type
class ProductoCatalogo:
    id: str
    nombre: str
    precio: int
    categoria: str
    stock: int
    disponible: bool

# ==============================================
# Resolvers (Agregación de Subsistemas)
# ==============================================
@strawberry.type
class Query:
    @strawberry.field
    async def obtener_resumen_pedido(
        self, info, pedido_id: str, usuario_autenticado: str
    ) -> Optional[ResumenPedidoAgregado]:
        """Agrega datos del pedido (orders) con el catálogo extendido (inventory)."""
        headers = {
            "X-Gateway-Secret": INTERNAL_GATEWAY_SECRET,
            "X-Authenticated-User": usuario_autenticado,
            "X-Authenticated-Roles": "cliente,admin"
        }
        
        async with httpx.AsyncClient() as client:
            # 1. Consulta al subsistema Orders
            resp_pedidos = await client.get(f"{BACKEND_URL}/pedidos", headers=headers)
            # 2. Consulta al subsistema Inventory
            resp_productos = await client.get(f"{BACKEND_URL}/productos", headers=headers)

            if resp_pedidos.status_code != 200 or resp_productos.status_code != 200:
                raise HTTPException(status_code=502, detail="Error al consultar los microservicios internos")

            pedidos = resp_pedidos.json().get("data", [])
            productos_map = {p["id"]: p for p in resp_productos.json().get("data", [])}

            # Buscar el pedido solicitado
            pedido_target = next((p for p in pedidos if p["id"] == pedido_id), None)
            if not pedido_target:
                return None

            items_enriquecidos = []
            for item in pedido_target.get("items", []):
                prod_info = productos_map.get(item["producto_id"], {})
                items_enriquecidos.append(
                    ItemPedidoAgregado(
                        producto_id=item["producto_id"],
                        nombre=item.get("nombre", prod_info.get("nombre", "Producto")),
                        cantidad=item["cantidad"],
                        precio_unitario=item.get("precio_unitario", prod_info.get("precio", 0)),
                        subtotal=item["cantidad"] * item.get("precio_unitario", prod_info.get("precio", 0)),
                        categoria=prod_info.get("categoria", "Cerveza")
                    )
                )

            return ResumenPedidoAgregado(
                id=pedido_target["id"],
                cliente=usuario_autenticado,
                monto=pedido_target["monto"],
                estado=pedido_target["estado"],
                fecha=pedido_target["fecha"],
                items=items_enriquecidos
            )

    @strawberry.field
    async def catalogo_completo(self, info) -> List[ProductoCatalogo]:
        """Consulta el catálogo de inventario proyectando la disponibilidad."""
        headers = {"X-Gateway-Secret": INTERNAL_GATEWAY_SECRET}
        async with httpx.AsyncClient() as client:
            resp = await client.get(f"{BACKEND_URL}/productos", headers=headers)
            if resp.status_code != 200:
                raise HTTPException(status_code=502, detail="Error al obtener inventario")
            
            productos = resp.json().get("data", [])
            return [
                ProductoCatalogo(
                    id=p["id"],
                    nombre=p["nombre"],
                    precio=p["precio"],
                    categoria=p["categoria"],
                    stock=p["stock"],
                    disponible=p["stock"] > 0
                )
                for p in productos
            ]

schema = strawberry.Schema(query=Query)
graphql_app = GraphQLRouter(schema)

app = FastAPI(
    title="Craft & Beer - GraphQL Gateway",
    description="Servicio interno de agregación GraphQL para agregaciones multitabla"
)
app.include_router(graphql_app, prefix="/graphql")