import json
import logging
import os
import re
import secrets
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

import stomp
from fastapi import FastAPI, Header, HTTPException, Depends
from pydantic import BaseModel, Field

logger = logging.getLogger("backend_api")

app = FastAPI(
    title="Craft & Beer - Backend API",
    description="API ubicada y enrutada por API Gateway para inventario de cervezas"
)

INTERNAL_GATEWAY_SECRET = os.getenv("INTERNAL_GATEWAY_SECRET")

if not INTERNAL_GATEWAY_SECRET:
    raise RuntimeError("CRÍTICO: INTERNAL_GATEWAY_SECRET no está configurado en el entorno.")

# Mensajería: los pedidos se publican en una cola de RabbitMQ mediante STOMP.
STOMP_USER = os.getenv("STOMP_USER")
STOMP_PASSWORD = os.getenv("STOMP_PASSWORD")
if not STOMP_USER or not STOMP_PASSWORD:
    raise RuntimeError("CRÍTICO: STOMP_USER y STOMP_PASSWORD no están configurados en el entorno.")
STOMP_HOST = os.getenv("STOMP_HOST", "127.0.0.1")
STOMP_PORT = int(os.getenv("STOMP_PORT", "61613"))
DESTINO_PEDIDOS = "/queue/pedidos"
# Cada pedido se publica pidiendo un RECEIPT: el broker confirma que lo recibió y, si no llega
# en este tiempo, el pedido se anula y se devuelve el stock. STOMP_CONFIRMAR_ENTREGA=0 lo desactiva.
STOMP_CONFIRMAR_ENTREGA = os.getenv("STOMP_CONFIRMAR_ENTREGA", "1") != "0"
STOMP_TIMEOUT_CONFIRMACION = float(os.getenv("STOMP_TIMEOUT_CONFIRMACION", "5"))

# La base de datos queda junto a este archivo (o en BACKEND_DB_PATH)
DB_PATH = os.getenv("BACKEND_DB_PATH", str(Path(__file__).with_name("craftbeer_backend.db")))

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
MAX_MENSAJES_SOPORTE_POR_HORA = 5
COLUMNAS_PRODUCTO = "id, nombre, precio, categoria, stock"

# Productos iniciales: solo se cargan si la tabla está vacía.
# El backend entrega datos (nombre, precio, categoría, stock); la imagen y el color de cada
# tarjeta los decide el frontend.
PRODUCTOS_INICIALES = [
    ("1", '"Hops & Glory" American IPA', 3500, "IPA", 10),
    ("2", '"Nebulosa" Hazy IPA', 4200, "IPA", 15),
    ("3", '"Doble Impacto" Double IPA', 4500, "IPA", 8),
    ("4", '"Despertar" Coffee Porter', 3500, "Porter y Stout", 12),
    ("5", '"Abismo" Imperial Stout', 4800, "Porter y Stout", 5),
    ("6", '"Oasis" Blonde Ale', 2800, "Blonde Ale", 20),
]


# ==============================================
# Base de datos (SQLite)
# ==============================================
@contextmanager
def bd():
    """Una conexión por operación. Autocommit: las transacciones se piden de forma explícita."""
    con = sqlite3.connect(DB_PATH, timeout=10, isolation_level=None)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    try:
        yield con
    finally:
        con.close()


@contextmanager
def transaccion(con):
    """BEGIN IMMEDIATE toma el bloqueo de escritura desde el inicio: validar y descontar
    stock ocurre de forma atómica, incluso entre varios hilos o procesos."""
    con.execute("BEGIN IMMEDIATE")
    try:
        yield
        con.execute("COMMIT")
    except BaseException:
        con.execute("ROLLBACK")
        raise


def inicializar_bd():
    with bd() as con:
        con.executescript("""
            CREATE TABLE IF NOT EXISTS productos (
                id TEXT PRIMARY KEY,
                nombre TEXT NOT NULL,
                precio INTEGER NOT NULL,
                categoria TEXT NOT NULL,
                stock INTEGER NOT NULL CHECK (stock >= 0)
            );
            CREATE TABLE IF NOT EXISTS pedidos (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                cliente TEXT NOT NULL,
                monto INTEGER NOT NULL,
                estado TEXT NOT NULL,
                creado REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS pedido_items (
                pedido_id INTEGER NOT NULL REFERENCES pedidos(id),
                producto_id TEXT NOT NULL REFERENCES productos(id),
                cantidad INTEGER NOT NULL,
                precio_unitario INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS mensajes_soporte (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                usuario TEXT NOT NULL,
                email TEXT NOT NULL,
                asunto TEXT NOT NULL,
                mensaje TEXT NOT NULL,
                creado REAL NOT NULL
            );
        """)

        columnas = {fila["name"] for fila in con.execute("PRAGMA table_info(productos)")}
        if "categoria" not in columnas:
            # Base creada con una versión anterior, que guardaba la imagen y la clase CSS en el
            # backend: se agrega la columna nueva y se conservan los datos y el stock existentes.
            con.execute("ALTER TABLE productos ADD COLUMN categoria TEXT NOT NULL DEFAULT 'Cerveza'")
            for id_producto, _, _, categoria, _ in PRODUCTOS_INICIALES:
                con.execute("UPDATE productos SET categoria = ? WHERE id = ?", (categoria, id_producto))

        if con.execute("SELECT COUNT(*) FROM productos").fetchone()[0] == 0:
            con.executemany(
                "INSERT INTO productos (id, nombre, precio, categoria, stock) VALUES (?, ?, ?, ?, ?)",
                PRODUCTOS_INICIALES
            )


inicializar_bd()


def a_iso(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat()


class AjusteStock(BaseModel):
    cantidad: int = Field(gt=0, le=10_000, description="Unidades que se suman al stock actual")


class LineaPedido(BaseModel):
    producto_id: str = Field(min_length=1, max_length=10)
    cantidad: int = Field(gt=0, le=999)


class NuevoPedido(BaseModel):
    items: list[LineaPedido] = Field(min_length=1, max_length=20)


class NuevoMensajeSoporte(BaseModel):
    email: str = Field(max_length=120)
    asunto: str = Field(min_length=1, max_length=120)
    mensaje: str = Field(min_length=1, max_length=2000)


def verificar_gateway(x_gateway_secret: str = Header(default="")):
    # Se comparan bytes: con texto, un header con caracteres no ASCII provocaría un error 500
    valid = secrets.compare_digest(
        x_gateway_secret.encode("utf-8"), INTERNAL_GATEWAY_SECRET.encode("utf-8")
    )
    if not valid:
        raise HTTPException(
            status_code=403,
            detail="Solicitud no autorizada desde Gateway"
        )


def requiere_rol(rol: str):
    """Dependencia que exige un rol. El gateway envía los roles ya validados en X-Authenticated-Roles."""
    def verificar(x_authenticated_roles: str | None = Header(default=None)):
        roles = [r.strip() for r in (x_authenticated_roles or "").split(",")]
        if rol not in roles:
            raise HTTPException(status_code=403, detail="Permiso insuficiente para esta operación")
    return verificar


@app.get("/health", dependencies=[Depends(verificar_gateway)])
def health(x_authenticated_client: str | None = Header(default=None)):
    return {
        "authenticated_client": x_authenticated_client,
        "status": "OK",
        "service": "Craft & Beer Backend API"
    }

@app.get("/productos", dependencies=[Depends(verificar_gateway)])
def productos(
    x_authenticated_client: str | None = Header(default=None),
    x_authenticated_user: str | None = Header(default=None),
    x_authenticated_roles: str | None = Header(default=None)
):
    """Retorna el inventario de cervezas de la tienda para el frontend JS"""
    with bd() as con:
        filas = con.execute(
            f"SELECT {COLUMNAS_PRODUCTO} FROM productos ORDER BY CAST(id AS INTEGER)"
        ).fetchall()
    return {
        "identidad": {
            "cliente_id": x_authenticated_client,
            "usuario": x_authenticated_user,
            "roles": x_authenticated_roles
        },
        "data": [dict(fila) for fila in filas]
    }

@app.patch(
    "/productos/{producto_id}/stock",
    dependencies=[Depends(verificar_gateway), Depends(requiere_rol("admin"))]
)
def ajustar_stock(producto_id: str, ajuste: AjusteStock):
    """Suma unidades al stock de un producto. Solo para administradores."""
    with bd() as con:
        with transaccion(con):
            actualizado = con.execute(
                "UPDATE productos SET stock = stock + ? WHERE id = ?", (ajuste.cantidad, producto_id)
            )
            if actualizado.rowcount == 0:
                raise HTTPException(status_code=404, detail="Producto no encontrado")
            fila = con.execute(
                f"SELECT {COLUMNAS_PRODUCTO} FROM productos WHERE id = ?", (producto_id,)
            ).fetchone()
    return dict(fila)


def devolver_stock(pedido_id: int, lineas):
    """Revierte la reserva de un pedido que no se pudo publicar. 'lineas' = [(producto_id, cantidad)]."""
    with bd() as con:
        with transaccion(con):
            for producto_id, cantidad in lineas:
                con.execute("UPDATE productos SET stock = stock + ? WHERE id = ?", (cantidad, producto_id))
            con.execute("UPDATE pedidos SET estado = 'fallido' WHERE id = ?", (pedido_id,))


class EscuchaConfirmacion(stomp.ConnectionListener):
    """Espera el RECEIPT con el que el broker confirma que recibió el mensaje."""

    def __init__(self, id_recibo: str):
        self.id_recibo = id_recibo
        self.confirmado = threading.Event()
        self.error = None

    def on_receipt(self, frame):
        if frame.headers.get("receipt-id") == self.id_recibo:
            self.confirmado.set()

    def on_error(self, frame):
        self.error = frame.body
        self.confirmado.set()


def publicar_pedido(mensaje: dict):
    """Publica el pedido en la cola de RabbitMQ por STOMP y espera la confirmación del broker.
    Lanza una excepción si no se pudo entregar."""
    conexion = stomp.Connection12([(STOMP_HOST, STOMP_PORT)], vhost="/")
    headers = {
        "content-type": "application/json; charset=utf-8",
        "x-formato": "json",
        "persistent": "true",
    }
    escucha = None
    if STOMP_CONFIRMAR_ENTREGA:
        id_recibo = f"pedido-{mensaje['id']}-{secrets.token_hex(4)}"
        escucha = EscuchaConfirmacion(id_recibo)
        conexion.set_listener("confirmacion", escucha)
        headers["receipt"] = id_recibo
    try:
        conexion.connect(STOMP_USER, STOMP_PASSWORD, wait=True)
        conexion.send(
            destination=DESTINO_PEDIDOS,
            body=json.dumps(mensaje, ensure_ascii=False),
            headers=headers,
        )
        if escucha is not None:
            if not escucha.confirmado.wait(STOMP_TIMEOUT_CONFIRMACION):
                raise TimeoutError(
                    f"el broker no confirmó el pedido en {STOMP_TIMEOUT_CONFIRMACION} segundos"
                )
            if escucha.error:
                raise RuntimeError(f"el broker rechazó el pedido: {escucha.error}")
    finally:
        if conexion.is_connected():
            conexion.disconnect()


@app.post(
    "/pedidos",
    status_code=201,
    dependencies=[Depends(verificar_gateway), Depends(requiere_rol("cliente"))]
)
def crear_pedido(pedido: NuevoPedido, x_authenticated_user: str | None = Header(default=None)):
    """Confirma un pedido: reserva el stock de forma atómica, lo guarda y lo publica en la cola."""
    if not x_authenticated_user:
        raise HTTPException(status_code=401, detail="El gateway no informó la identidad del usuario")

    ids = [item.producto_id for item in pedido.items]
    if len(set(ids)) != len(ids):
        raise HTTPException(status_code=400, detail="Hay productos repetidos en el pedido")

    # Validar, descontar y registrar el pedido en una sola transacción: dos pedidos
    # simultáneos no pueden llevarse la misma última unidad.
    with bd() as con:
        with transaccion(con):
            lineas = []  # (fila del producto, cantidad)
            for item in pedido.items:
                producto = con.execute(
                    f"SELECT {COLUMNAS_PRODUCTO} FROM productos WHERE id = ?", (item.producto_id,)
                ).fetchone()
                if producto is None:
                    raise HTTPException(status_code=404, detail=f"El producto {item.producto_id} no existe")
                if producto["stock"] < item.cantidad:
                    raise HTTPException(
                        status_code=409,
                        detail=f"Stock insuficiente de {producto['nombre']}: disponibles {producto['stock']}"
                    )
                lineas.append((producto, item.cantidad))

            monto = sum(producto["precio"] * cantidad for producto, cantidad in lineas)
            numero = con.execute(
                "INSERT INTO pedidos (cliente, monto, estado, creado) VALUES (?, ?, 'recibido', ?)",
                (x_authenticated_user, monto, time.time())
            ).lastrowid
            for producto, cantidad in lineas:
                con.execute("UPDATE productos SET stock = stock - ? WHERE id = ?", (cantidad, producto["id"]))
                con.execute(
                    "INSERT INTO pedido_items (pedido_id, producto_id, cantidad, precio_unitario) VALUES (?, ?, ?, ?)",
                    (numero, producto["id"], cantidad, producto["precio"])
                )

    mensaje = {
        "id": f"{numero:06d}",
        "cliente": x_authenticated_user,
        "items": [{"producto": int(producto["id"]), "cantidad": cantidad} for producto, cantidad in lineas],
        "monto": monto,
    }

    try:
        publicar_pedido(mensaje)
    except Exception:
        logger.exception("No se pudo publicar el pedido %s en la cola; se devuelve el stock", mensaje["id"])
        devolver_stock(numero, [(producto["id"], cantidad) for producto, cantidad in lineas])
        raise HTTPException(
            status_code=503,
            detail="El sistema de pedidos no está disponible. Intenta nuevamente en unos minutos"
        )

    return {
        "id": mensaje["id"],
        "cliente": x_authenticated_user,
        "items": [
            {"producto_id": producto["id"], "nombre": producto["nombre"],
             "cantidad": cantidad, "subtotal": producto["precio"] * cantidad}
            for producto, cantidad in lineas
        ],
        "monto": monto,
        "estado": "recibido"
    }


@app.get(
    "/pedidos",
    dependencies=[Depends(verificar_gateway), Depends(requiere_rol("cliente"))]
)
def mis_pedidos(x_authenticated_user: str | None = Header(default=None)):
    """Historial del usuario autenticado (los 50 más recientes). Los pedidos que no se pudieron
    entregar a la cola (estado 'fallido') no se muestran: el stock se devolvió y el cliente recibió un error."""
    if not x_authenticated_user:
        raise HTTPException(status_code=401, detail="El gateway no informó la identidad del usuario")

    with bd() as con:
        pedidos = con.execute(
            "SELECT id, monto, estado, creado FROM pedidos "
            "WHERE cliente = ? AND estado != 'fallido' ORDER BY id DESC LIMIT 50",
            (x_authenticated_user,)
        ).fetchall()
        items_por_pedido = {}
        if pedidos:
            ids = [pedido["id"] for pedido in pedidos]
            marcadores = ",".join("?" * len(ids))
            filas = con.execute(
                "SELECT pi.pedido_id, pi.producto_id, pr.nombre, pi.cantidad, pi.precio_unitario "
                "FROM pedido_items pi JOIN productos pr ON pr.id = pi.producto_id "
                "WHERE pi.pedido_id IN (" + marcadores + ") ORDER BY pi.rowid",
                ids
            ).fetchall()
            for fila in filas:
                items_por_pedido.setdefault(fila["pedido_id"], []).append({
                    "producto_id": fila["producto_id"],
                    "nombre": fila["nombre"],
                    "cantidad": fila["cantidad"],
                    "precio_unitario": fila["precio_unitario"],
                })

    return {
        "data": [
            {
                "id": f"{pedido['id']:06d}",
                "fecha": a_iso(pedido["creado"]),
                "estado": pedido["estado"],
                "monto": pedido["monto"],
                "items": items_por_pedido.get(pedido["id"], []),
            }
            for pedido in pedidos
        ]
    }


@app.post(
    "/soporte",
    status_code=201,
    dependencies=[Depends(verificar_gateway), Depends(requiere_rol("cliente"))]
)
def enviar_mensaje_soporte(datos: NuevoMensajeSoporte, x_authenticated_user: str | None = Header(default=None)):
    """Guarda un mensaje de contacto del usuario autenticado (máximo 5 por hora)."""
    if not x_authenticated_user:
        raise HTTPException(status_code=401, detail="El gateway no informó la identidad del usuario")

    email = datos.email.strip().lower()
    asunto = datos.asunto.strip()
    mensaje = datos.mensaje.strip()
    if not EMAIL_RE.match(email):
        raise HTTPException(status_code=422, detail="Correo electrónico inválido")
    if not asunto or not mensaje:
        raise HTTPException(status_code=422, detail="El asunto y el mensaje no pueden estar vacíos")

    ahora = time.time()
    with bd() as con:
        with transaccion(con):
            enviados = con.execute(
                "SELECT COUNT(*) FROM mensajes_soporte WHERE usuario = ? AND creado > ?",
                (x_authenticated_user, ahora - 3600)
            ).fetchone()[0]
            if enviados >= MAX_MENSAJES_SOPORTE_POR_HORA:
                raise HTTPException(
                    status_code=429,
                    detail="Ya enviaste varios mensajes en la última hora. Intenta nuevamente más tarde",
                    headers={"Retry-After": "3600"}
                )
            numero = con.execute(
                "INSERT INTO mensajes_soporte (usuario, email, asunto, mensaje, creado) VALUES (?, ?, ?, ?, ?)",
                (x_authenticated_user, email, asunto, mensaje, ahora)
            ).lastrowid
    return {"id": numero, "estado": "recibido"}


@app.get(
    "/soporte",
    dependencies=[Depends(verificar_gateway), Depends(requiere_rol("admin"))]
)
def listar_mensajes_soporte():
    """Mensajes de contacto recibidos (los 100 más recientes). Solo para administradores."""
    with bd() as con:
        filas = con.execute(
            "SELECT id, usuario, email, asunto, mensaje, creado FROM mensajes_soporte ORDER BY id DESC LIMIT 100"
        ).fetchall()
    return {
        "data": [
            {"id": fila["id"], "usuario": fila["usuario"], "email": fila["email"], "asunto": fila["asunto"],
             "mensaje": fila["mensaje"], "fecha": a_iso(fila["creado"])}
            for fila in filas
        ]
    }