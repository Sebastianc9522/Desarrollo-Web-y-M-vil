# Craft & Beer — puesta en marcha (Windows / PowerShell)

Este archivo va en la raíz del proyecto (`Proyecto 3 2.0`), junto a las carpetas `apigateway` y `frontend`,
y junto a `requirements.txt` y `.gitignore`. En todos los comandos, cambia `C:\ruta\a\Proyecto 3 2.0` por la ruta real
(las comillas son necesarias porque el nombre de la carpeta tiene espacios).

## Cómo encaja todo

```
Navegador (frontend, puerto 8080)
   ├── login / registro / logout ──► auth-service (8100) ──► auth_service.db
   └── productos / pedidos / soporte ► gateway (8000) ──► backend_api (9000) ──► craftbeer_backend.db
                                          │  │                      └──► RabbitMQ /queue/pedidos (61613) ──► consumidor
                                          │  └─ valida el token con auth-service (/introspect)
                                          └──── lee sus secretos en Vault (8200)
```

## Requisitos previos

- Python 3.10 o superior.
- [Vault](https://developer.hashicorp.com/vault/install) (el comando `vault` debe funcionar en la terminal).
- RabbitMQ (necesita Erlang) con sus comandos `rabbitmqctl` y `rabbitmq-plugins` disponibles. Si usas el menú de inicio,
  abre "RabbitMQ Command Prompt (sbin dir)" para los comandos de RabbitMQ; o instala RabbitMQ con Docker (ver más abajo).

## 1. Preparación (se hace una sola vez)

### 1.1 Entorno de Python

```powershell
cd "C:\ruta\a\Proyecto 3 2.0"
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

Si PowerShell no deja activar el entorno por permisos, ejecuta antes `Set-ExecutionPolicy -Scope Process Bypass`.

### 1.2 Archivo `variables.ps1` (secretos y credenciales)

Crea en la raíz un archivo con las variables que usan los servicios. Los dos secretos se generan al azar y **deben ser
los mismos** en Vault, en el auth-service y en el backend; por eso quedan guardados en un solo archivo que cada terminal carga.
La contraseña que elijas será la de `nicolas@ejemplo.com` (administrador); no uses comillas ni el signo `$`.

```powershell
function NuevoSecreto { $b = New-Object byte[] 32; [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($b); -join ($b | ForEach-Object { $_.ToString("x2") }) }
$clave = Read-Host "Elige la contraseña de nicolas@ejemplo.com (mínimo 8 caracteres)"
@"
`$env:AUTH_INTROSPECTION_SECRET = "$(NuevoSecreto)"
`$env:INTERNAL_GATEWAY_SECRET = "$(NuevoSecreto)"
`$env:AUTH_ADMIN_PASSWORD = "$clave"
`$env:STOMP_USER = "demo"
`$env:STOMP_PASSWORD = "demo123"
`$env:VAULT_ADDR = "http://127.0.0.1:8200"
"@ | Set-Content -Encoding utf8 variables.ps1
```

`variables.ps1` contiene secretos: está en `.gitignore` y no debe subirse a ningún repositorio.
`AUTH_ADMIN_PASSWORD` solo se usa la primera vez que arranca el auth-service (cuando crea su base de datos).

### 1.3 RabbitMQ

```powershell
rabbitmq-plugins enable rabbitmq_stomp
rabbitmqctl add_user demo demo123
rabbitmqctl set_permissions -p / demo ".*" ".*" ".*"
```

- Si el usuario `demo` ya existe (por ejemplo, de las clases), omite `add_user`. Si usas otro usuario, cambia
  `STOMP_USER` y `STOMP_PASSWORD` en `variables.ps1`.
- Comprueba que el puerto STOMP responde: `Test-NetConnection 127.0.0.1 -Port 61613` debe mostrar `TcpTestSucceeded : True`.
- Alternativa con Docker:
  ```powershell
  docker run -d --name rabbit -p 5672:5672 -p 15672:15672 -p 61613:61613 rabbitmq:3-management
  docker exec rabbit rabbitmq-plugins enable rabbitmq_stomp
  docker exec rabbit rabbitmqctl add_user demo demo123
  docker exec rabbit rabbitmqctl set_permissions -p / demo ".*" ".*" ".*"
  ```

## 2. Arranque (cada vez que trabajes con el proyecto)

Cada terminal empieza con las mismas tres líneas (se indican como "Preámbulo"):

```powershell
cd "C:\ruta\a\Proyecto 3 2.0"
.\.venv\Scripts\Activate.ps1
. .\variables.ps1
```

### Terminal 1 — Vault (déjala abierta)

```powershell
cd "C:\ruta\a\Proyecto 3 2.0"
. .\variables.ps1
vault server -dev -dev-root-token-id="root"
```

### Terminal 2 — Secretos de Vault (se ejecuta una vez cada vez que se inicia Vault; luego se puede cerrar)

Vault en modo desarrollo guarda todo en memoria: si lo reinicias, repite este paso.

```powershell
cd "C:\ruta\a\Proyecto 3 2.0"
. .\variables.ps1
$env:VAULT_TOKEN = "root"

# 1) Guardar los secretos que lee el gateway
vault kv put secret/gateway "auth_introspection_secret=$env:AUTH_INTROSPECTION_SECRET" "backend_shared_secret=$env:INTERNAL_GATEWAY_SECRET"

# 2) Política de mínimo privilegio: solo puede leer ese secreto
@'
path "secret/data/gateway" { capabilities = ["read"] }
'@ | Set-Content -Encoding ascii gateway-policy.hcl
vault policy write gateway gateway-policy.hcl

# 3) Token limitado para el gateway (el gateway NO usa el token root)
vault token create -policy=gateway -period=24h -field=token | Set-Content -Encoding ascii .vault-token-gateway
```

Comprobación opcional de que el token limitado funciona y no puede más de lo debido:

```powershell
$env:VAULT_TOKEN = (Get-Content .vault-token-gateway).Trim()
vault kv get secret/gateway          # debe mostrar los dos secretos
vault kv put secret/otro x=1         # debe fallar con "permission denied"
```

### Terminal 3 — auth-service (puerto 8100)

```powershell
# Preámbulo
cd apigateway\auth-service
uvicorn auth-service:app --host 127.0.0.1 --port 8100
```

### Terminal 4 — backend (puerto 9000)

```powershell
# Preámbulo
cd apigateway\fastapi
uvicorn backend_api:app --host 127.0.0.1 --port 9000
```

### Terminal 5 — gateway (puerto 8000)

```powershell
# Preámbulo
cd apigateway\gateway
$env:VAULT_TOKEN = (Get-Content ..\..\.vault-token-gateway).Trim()
uvicorn gateway:app --host 127.0.0.1 --port 8000
```

### Terminal 6 — consumidor de pedidos

```powershell
# Preámbulo
cd apigateway\stomp
python consumidor_cerveceria.py
```

Si RabbitMQ no está disponible, el consumidor avisa y reintenta solo (1, 2, 4... hasta 30 segundos).

### Terminal 7 — frontend (puerto 8080)

```powershell
cd "C:\ruta\a\Proyecto 3 2.0\frontend"
python -m http.server 8080
```

Abre `http://127.0.0.1:8080/index.html`. No abras los HTML con doble clic: el navegador bloquea las llamadas a los
servicios (CORS). Si sirves el frontend en otro puerto, define antes de iniciar el gateway y el auth-service:
`$env:FRONTEND_ORIGINS = "http://127.0.0.1:PUERTO"`.

## 3. Prueba rápida

1. En `index.html`, pulsa **Registro** y crea una cuenta: debe iniciar sesión sola y mostrar "Hola, <tu nombre>".
2. Ve a **Productos**, agrega cervezas al carrito y pulsa **Pagar Ahora**: aparece "Pedido N° ... recibido".
3. En la Terminal 6 (consumidor) debe aparecer el pedido, y **Mis pedidos** (cabecera) debe listarlo.
4. Escribe en la barra de búsqueda (por ejemplo "ipa" o "stout"): se filtran las tarjetas.
5. Ve a **Eventos** → **Más información**: abre Soporte con el asunto escrito; envía un mensaje.
6. Cierra sesión e inicia con `nicolas@ejemplo.com` y la contraseña que elegiste: aparece el botón **Stock** en los
   productos y, en Soporte, la lista de **Mensajes recibidos**.
7. (Opcional) Detén RabbitMQ y haz un pedido: debe avisar que el sistema de pedidos no está disponible, conservar el
   carrito y no descontar stock.

## 4. Problemas frecuentes

| Síntoma | Causa probable | Qué hacer |
|---|---|---|
| "Failed to fetch" o error de CORS en la consola del navegador | El frontend no se sirve desde un origen permitido | Usa `python -m http.server 8080` o define `FRONTEND_ORIGINS` (ver arriba) |
| Un servicio no arranca y dice `CRÍTICO: ... no está configurado` | Falta cargar `variables.ps1` (o `VAULT_TOKEN` en el gateway) | Ejecuta el preámbulo; en el gateway, la línea del token |
| El gateway responde 502 en todo | Los secretos de Vault no coinciden con los servicios, o Vault no está listo | Repite la Terminal 2; revisa el log del gateway, que explica la causa |
| El backend responde 403 a todo lo que pasa por el gateway | `backend_shared_secret` de Vault distinto de `INTERNAL_GATEWAY_SECRET` | Repite la Terminal 2 con el mismo `variables.ps1` y reinicia el backend |
| Los pedidos responden 503 aunque RabbitMQ esté activo | El broker no confirmó el mensaje a tiempo (o el usuario no tiene permisos) | Revisa el log del backend; como prueba, `$env:STOMP_CONFIRMAR_ENTREGA = "0"` antes de iniciar el backend |
| Login con 429 | 5 intentos fallidos desde la misma IP y usuario | Esperar unos minutos (el aviso lo indica) |
| Registro con 429 | 10 intentos de registro en una hora desde la misma IP | Esperar, o subir `MAX_REGISTROS_POR_HORA` en `auth-service.py` |
| `uvicorn: Error loading ASGI app` | Estás en otra carpeta | Ejecuta el comando dentro de la carpeta del servicio |
| El puerto ya está en uso | Un servicio anterior sigue abierto | Ciérralo (Ctrl+C en su terminal) o cambia el puerto |
| La contraseña de `nicolas` no es la que elegí | `AUTH_ADMIN_PASSWORD` solo se aplica al crear la base | Detén el auth-service, borra `apigateway\auth-service\auth_service.db` y arranca de nuevo |

## 5. Notas

- Las bases de datos (`auth_service.db` y `craftbeer_backend.db`) se crean solas la primera vez y quedan junto a cada servicio.
  Para partir de cero, detén los servicios y bórralas.
- Los tokens de sesión duran 15 minutos; al vencer, la sesión se cierra sola y la página lo avisa.
- Limitación conocida: si el backend se cae justo después de guardar un pedido y antes de publicarlo en la cola,
  ese pedido queda registrado sin mensaje en RabbitMQ.
- Vault en modo desarrollo (`-dev`) es solo para pruebas y demostraciones: no usa HTTPS ni guarda datos en disco.
