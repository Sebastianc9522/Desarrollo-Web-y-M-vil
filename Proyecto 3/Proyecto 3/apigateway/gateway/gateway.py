import asyncio
import logging
import os
import re
import time
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, Depends, HTTPException, Request, Response
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from fastapi.middleware.cors import CORSMiddleware

logger = logging.getLogger("gateway")


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Un solo cliente HTTP compartido por todas las peticiones (reutiliza conexiones)
    app.state.http = httpx.AsyncClient()
    try:
        yield
    finally:
        await app.state.http.aclose()


app = FastAPI(
    title="Craft & Beer - Secure API Gateway",
    description="API Gateway con HashiCorp Vault y Auth Service integrados",
    lifespan=lifespan
)

# CORS: solo los orígenes desde donde se sirve el frontend (el JS del navegador).
# Se pueden cambiar con FRONTEND_ORIGINS, separados por comas.
ORIGENES_POR_DEFECTO = (
    "http://127.0.0.1:5500,http://localhost:5500,http://127.0.0.1:8080,http://localhost:8080"
)
ORIGENES_FRONTEND = [
    origen.strip()
    for origen in os.getenv("FRONTEND_ORIGINS", ORIGENES_POR_DEFECTO).split(",")
    if origen.strip()
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=ORIGENES_FRONTEND,
    allow_credentials=False,  # la autenticación va en el header Bearer, no en cookies
    allow_methods=["GET", "POST", "PATCH"],
    allow_headers=["Authorization", "Content-Type"],
)

security = HTTPBearer(auto_error=False)

# Direcciones base (por defecto asumen que todo corre en localhost en sus respectivos puertos)
AUTH_SERVICE_URL = os.getenv("AUTH_SERVICE_URL", "http://127.0.0.1:8100")
VAULT_ADDR = os.getenv("VAULT_ADDR", "http://127.0.0.1:8200")
BACKEND_URL = os.getenv("BACKEND_URL", "http://127.0.0.1:9000")

# ¡El token de Vault es obligatorio!
VAULT_TOKEN = os.getenv("VAULT_TOKEN")

if not VAULT_TOKEN:
    raise RuntimeError("CRÍTICO: VAULT_TOKEN no está configurado.")

# Segundos que se reutilizan los secretos leídos de Vault (0 = leer en cada petición)
VAULT_CACHE_TTL = int(os.getenv("VAULT_CACHE_TTL", "60"))

# Solo estas rutas llegan al backend. Cada endpoint nuevo del backend se debe agregar aquí.
# (ruta sin el prefijo /api, método)
RUTAS_PERMITIDAS = [
    ("GET", re.compile(r"health")),
    ("GET", re.compile(r"productos")),
    ("PATCH", re.compile(r"productos/[A-Za-z0-9_-]{1,10}/stock")),
    ("POST", re.compile(r"pedidos")),
    ("GET", re.compile(r"pedidos")),
    ("POST", re.compile(r"soporte")),
    ("GET", re.compile(r"soporte")),
    ("POST", re.compile(r"graphql")),
]
MAX_BODY_BYTES = 64 * 1024

GRAPHQL_SERVICE_URL = os.getenv("GRAPHQL_SERVICE_URL", "http://127.0.0.1:9100")

def validar_ruta(metodo: str, path: str):
    """404 si la ruta no existe, 405 si existe pero con otro método."""
    metodos_de_la_ruta = [m for m, patron in RUTAS_PERMITIDAS if patron.fullmatch(path)]
    if not metodos_de_la_ruta:
        raise HTTPException(status_code=404, detail="Ruta no disponible")
    if metodo not in metodos_de_la_ruta:
        raise HTTPException(
            status_code=405,
            detail="Método no permitido para esta ruta",
            headers={"Allow": ", ".join(metodos_de_la_ruta)}
        )


# ==============================================
# Secretos desde Vault (con caché)
# ==============================================
_secretos = {"valor": None, "expira": 0.0}
_secretos_lock = asyncio.Lock()


def invalidar_cache_secretos():
    _secretos["valor"] = None
    _secretos["expira"] = 0.0


def _secretos_vigentes():
    if _secretos["valor"] is not None and time.monotonic() < _secretos["expira"]:
        return _secretos["valor"]
    return None


async def get_gateway_secrets(http):
    """Obtiene las contraseñas desde HashiCorp Vault y las reutiliza VAULT_CACHE_TTL segundos."""
    vigentes = _secretos_vigentes()
    if vigentes is not None:
        return vigentes

    async with _secretos_lock:
        vigentes = _secretos_vigentes()  # otra petición pudo renovarlos mientras esperábamos
        if vigentes is not None:
            return vigentes

        try:
            response = await http.get(
                f"{VAULT_ADDR}/v1/secret/data/gateway",
                headers={"X-Vault-Token": VAULT_TOKEN},
                timeout=5.0
            )
        except httpx.RequestError:
            logger.error("Vault no responde en %s", VAULT_ADDR)
            raise HTTPException(status_code=502, detail="No fue posible conectarse con Vault")

        if response.status_code != 200:
            logger.error("Vault respondió %s al leer secret/data/gateway", response.status_code)
            raise HTTPException(status_code=502, detail="No fue posible autenticarse con Vault")

        try:
            # En KV v2 de Vault, los datos vienen anidados en data -> data
            secretos = response.json()["data"]["data"]
            if not all(secretos.get(k) for k in ("auth_introspection_secret", "backend_shared_secret")):
                raise KeyError("faltan secretos")
        except (ValueError, KeyError, TypeError, AttributeError):
            logger.error("La respuesta de Vault no contiene auth_introspection_secret y backend_shared_secret")
            raise HTTPException(status_code=502, detail="Secretos del gateway incompletos en Vault")

        _secretos["valor"] = secretos
        _secretos["expira"] = time.monotonic() + VAULT_CACHE_TTL
        return secretos


# ==============================================
# Autenticación y proxy
# ==============================================
async def authenticate_client(request: Request, credentials: HTTPAuthorizationCredentials = Depends(security)):
    """Valida el token del usuario consultando al Auth Service"""
    if not credentials:
        raise HTTPException(status_code=401, detail="Bearer token requerido")

    http = request.app.state.http

    # 1. Obtenemos los secretos desde Vault (en caché)
    gateway_secrets = await get_gateway_secrets(http)
    introspection_secret = gateway_secrets["auth_introspection_secret"]

    try:
        # 2. Consultamos al Auth Service
        response = await http.post(
            f"{AUTH_SERVICE_URL}/introspect",
            json={"token": credentials.credentials},
            headers={"X-Gateway-Auth-Secret": introspection_secret},
            timeout=5.0
        )
    except httpx.RequestError:
        raise HTTPException(status_code=502, detail="Error consultando al Auth Service")

    # Un fallo entre servicios no debe confundirse con un token vencido (401):
    # se registra la causa real y al cliente se le responde 502.
    if response.status_code == 403:
        invalidar_cache_secretos()  # quizá el secreto se rotó en Vault: la próxima petición lo vuelve a leer
        logger.error(
            "El Auth Service rechazó al gateway (403): revisar que 'auth_introspection_secret' "
            "en Vault coincida con AUTH_INTROSPECTION_SECRET"
        )
        raise HTTPException(status_code=502, detail="El Auth Service rechazó la consulta del gateway")
    if response.status_code != 200:
        logger.error("El Auth Service respondió %s en /introspect", response.status_code)
        raise HTTPException(status_code=502, detail="Respuesta inesperada del Auth Service")

    try:
        identity = response.json()
    except ValueError:
        logger.error("El Auth Service devolvió una respuesta que no es JSON en /introspect")
        raise HTTPException(status_code=502, detail="Respuesta inválida del Auth Service")

    if not identity.get("active", False):
        raise HTTPException(status_code=401, detail="Token inválido o expirado")

    # Si todo es correcto, devolvemos la identidad y pasamos el secreto del backend
    return {
        "client_id": "frontend-web",
        "user_id": identity["user_id"],
        "username": identity["username"],
        "roles": identity["roles"],
        "backend_secret": gateway_secrets["backend_shared_secret"]
    }


@app.api_route("/api/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
async def proxy(path: str, request: Request, auth=Depends(authenticate_client)):
    """Enruta las peticiones autorizadas hacia el Backend API, solo para las rutas permitidas"""
    validar_ruta(request.method, path)

    try:
        declarado = int(request.headers.get("content-length", "0"))
    except ValueError:
        declarado = 0
    if declarado > MAX_BODY_BYTES:
        raise HTTPException(status_code=413, detail="El cuerpo de la petición es demasiado grande")
    body = await request.body()
    if len(body) > MAX_BODY_BYTES:
        raise HTTPException(status_code=413, detail="El cuerpo de la petición es demasiado grande")

    if path == "graphql":
        target_url = f"{GRAPHQL_SERVICE_URL}/graphql"
    else:
        target_url = f"{BACKEND_URL}/{path}"

    # Inyectamos la seguridad extraída de Vault y la identidad del usuario para el backend
    gateway_headers = {
        "X-Gateway-Secret": auth["backend_secret"],
        "X-Authenticated-Client": auth["client_id"],
        "X-Authenticated-User": auth["username"],
        "X-Authenticated-Roles": ",".join(auth["roles"])
    }

    if "content-type" in request.headers:
        gateway_headers["content-type"] = request.headers["content-type"]

    try:
        upstream = await request.app.state.http.request(
            method=request.method,
            url=target_url,
            params=request.query_params,
            content=body,
            headers=gateway_headers,
            timeout=10.0
        )
    except httpx.RequestError:
        raise HTTPException(status_code=502, detail="Backend API no disponible")

    response_headers = {}
    if "content-type" in upstream.headers:
        response_headers["content-type"] = upstream.headers["content-type"]

    return Response(
        content=upstream.content,
        status_code=upstream.status_code,
        headers=response_headers
    )