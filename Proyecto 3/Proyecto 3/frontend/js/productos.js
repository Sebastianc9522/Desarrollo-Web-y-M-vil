// ==============================================
// CONFIGURACIÓN DE MICROSERVICIOS (las direcciones están en js/config.js)
// ==============================================
const GATEWAY_URL = CONFIG.GATEWAY_URL;
const AUTH_URL = CONFIG.AUTH_URL;

// La sesión y el carrito se guardan en sessionStorage: así sobreviven al cambiar de página
// y se borran al cerrar la pestaña.
const CLAVE_SESION = "craftbeer_sesion";
const CLAVE_CARRITO = "craftbeer_carrito";

let inventario = [];
let carrito = [];
let tokenActual = null;   // Token de la sesión (se valida en el servidor en cada petición)
let usuarioActual = null; // Usuario o correo devuelto por el login
let nombreActual = null;  // Nombre para mostrar en la cabecera
let rolesActuales = [];   // Roles devueltos por el login (ej: ["cliente", "admin"])
let pagando = false;      // Evita enviar el mismo pedido dos veces
let textoBusqueda = "";   // Lo que se escribió en la barra de búsqueda
let expiraEn = 0;         // Momento (en milisegundos) en que vence la sesión actual
let temporizadorSesion = null; // Cierra la sesión sola cuando vence

// ==============================================
// 0. UTILIDADES
// ==============================================
const formatoPesos = new Intl.NumberFormat("es-CL", { style: "currency", currency: "CLP" });

function formatearPrecio(valor) {
    return formatoPesos.format(valor); // 3500 -> "$3.500"
}

// Crea un elemento del DOM. Los textos se agregan como texto (nunca como HTML),
// así un nombre de producto con etiquetas no puede inyectar código en la página.
function crearNodo(etiqueta, atributos = {}, ...hijos) {
    const nodo = document.createElement(etiqueta);
    for (const [nombre, valor] of Object.entries(atributos)) {
        if (nombre.startsWith("on")) nodo.addEventListener(nombre.slice(2), valor);
        else nodo.setAttribute(nombre, valor);
    }
    hijos.forEach(hijo => nodo.append(hijo));
    return nodo;
}

function leerAlmacen(clave) {
    try {
        const texto = sessionStorage.getItem(clave);
        return texto ? JSON.parse(texto) : null;
    } catch (error) {
        return null;
    }
}

function escribirAlmacen(clave, valor) {
    try {
        if (valor === null) sessionStorage.removeItem(clave);
        else sessionStorage.setItem(clave, JSON.stringify(valor));
    } catch (error) {
        // Sin almacenamiento disponible: todo sigue funcionando, pero sin persistir entre páginas
    }
}

function cerrarModal(idModal) {
    const elemento = document.getElementById(idModal);
    const modal = elemento ? bootstrap.Modal.getInstance(elemento) : null;
    if (modal) modal.hide();
}

// ==============================================
// 1. SESIÓN
// ==============================================
function esAdmin() {
    return rolesActuales.includes("admin");
}

// layout.js usa esto para dibujar la cabecera
function obtenerSesion() {
    return tokenActual ? { username: usuarioActual, nombre: nombreActual, roles: rolesActuales } : null;
}

function notificarSesion() {
    document.dispatchEvent(new CustomEvent("sesion-cambiada"));
}

function establecerSesion(data, identificador) {
    tokenActual = data.access_token;
    usuarioActual = data.username || identificador;
    nombreActual = data.nombre || usuarioActual;
    rolesActuales = Array.isArray(data.roles) ? data.roles : [];
    expiraEn = Date.now() + (Number(data.expires_in) || 900) * 1000;
    escribirAlmacen(CLAVE_SESION, {
        token: tokenActual,
        username: usuarioActual,
        nombre: nombreActual,
        roles: rolesActuales,
        expiraEn: expiraEn
    });
    programarVencimiento();
    notificarSesion();
}

function cerrarSesionLocal() {
    tokenActual = null;
    usuarioActual = null;
    nombreActual = null;
    rolesActuales = [];
    expiraEn = 0;
    clearTimeout(temporizadorSesion);
    temporizadorSesion = null;
    escribirAlmacen(CLAVE_SESION, null);
    notificarSesion();
}

// Cuando el token vence, la sesión se cierra sola y se avisa, sin esperar a que la próxima
// petición reciba un 401.
function programarVencimiento() {
    clearTimeout(temporizadorSesion);
    temporizadorSesion = null;
    if (!tokenActual || !expiraEn) return;
    temporizadorSesion = setTimeout(verificarVencimiento, Math.max(expiraEn - Date.now(), 0) + 50);
}

function verificarVencimiento() {
    if (!tokenActual || !expiraEn) return;
    if (Date.now() < expiraEn) { // el temporizador saltó un poco antes de tiempo: se vuelve a programar
        programarVencimiento();
        return;
    }
    cerrarSesionLocal();
    cargarProductos(); // en productos, muestra el aviso de iniciar sesión (el carrito se conserva)
    if (document.visibilityState !== "hidden") alert("Tu sesión expiró. Inicia sesión nuevamente.");
}

function guardarCarrito() {
    escribirAlmacen(CLAVE_CARRITO, carrito);
}

// Recupera la sesión y el carrito guardados por la página anterior
function restaurarSesion() {
    const guardada = leerAlmacen(CLAVE_SESION);
    if (guardada && guardada.token && guardada.expiraEn > Date.now()) {
        tokenActual = guardada.token;
        usuarioActual = guardada.username;
        nombreActual = guardada.nombre || guardada.username;
        rolesActuales = Array.isArray(guardada.roles) ? guardada.roles : [];
        expiraEn = guardada.expiraEn;
        programarVencimiento();
    } else if (guardada) {
        escribirAlmacen(CLAVE_SESION, null); // la sesión guardada ya venció
    }

    const itemsGuardados = leerAlmacen(CLAVE_CARRITO);
    if (Array.isArray(itemsGuardados)) {
        carrito = itemsGuardados.filter(item =>
            item && typeof item.id === "string" && typeof item.nombre === "string" &&
            Number.isFinite(item.precio) && Number.isInteger(item.cantidad) && item.cantidad > 0
        );
    }
}

// ==============================================
// 2. AUTENTICACIÓN (LOGIN, REGISTRO Y LOGOUT)
// ==============================================
// Devuelve { ok: true, data } o { ok: false, mensaje } listo para mostrar al usuario
async function solicitarLogin(identificador, password) {
    try {
        const respuesta = await fetch(`${AUTH_URL}/login`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ username: identificador, password: password })
        });
        if (respuesta.status === 401) {
            return { ok: false, mensaje: "Correo o contraseña incorrectos." };
        }
        if (respuesta.status === 429) {
            return { ok: false, mensaje: "Demasiados intentos fallidos. Espera unos minutos antes de volver a intentar." };
        }
        if (!respuesta.ok) {
            return { ok: false, mensaje: `El servicio de autenticación respondió ${respuesta.status}.` };
        }
        return { ok: true, data: await respuesta.json() };
    } catch (error) {
        console.error("Error Auth:", error);
        return { ok: false, mensaje: "No se pudo conectar con el servicio de autenticación. Revisa que esté activo." };
    }
}

async function iniciarSesion(event) {
    // Evita que el formulario recargue la página
    if (event) event.preventDefault();

    const email = document.getElementById("loginEmail").value.trim();
    const campoPassword = document.getElementById("loginPassword");

    const resultado = await solicitarLogin(email, campoPassword.value);
    if (!resultado.ok) {
        alert(resultado.mensaje);
        return;
    }

    establecerSesion(resultado.data, email);
    campoPassword.value = "";
    cerrarModal("loginModal");
    alert(`¡Bienvenido de vuelta, ${nombreActual}!`);

    // Volvemos a cargar los productos ahora que estamos autenticados
    cargarProductos();
}

async function registrarse(event) {
    if (event) event.preventDefault();

    const nombre = document.getElementById("regNombre").value.trim();
    const email = document.getElementById("regEmail").value.trim();
    const campoPassword = document.getElementById("regPassword");
    const password = campoPassword.value;

    if (password.length < 8) {
        alert("La contraseña debe tener al menos 8 caracteres.");
        return;
    }

    let respuesta;
    try {
        respuesta = await fetch(`${AUTH_URL}/register`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ nombre: nombre, email: email, password: password })
        });
    } catch (error) {
        console.error("Error Auth:", error);
        alert("No se pudo conectar con el servicio de autenticación. Revisa que esté activo.");
        return;
    }

    if (respuesta.status === 409) {
        alert("Ya existe una cuenta con ese correo.");
        return;
    }
    if (respuesta.status === 429) {
        alert("Demasiados intentos de registro desde tu red. Intenta nuevamente más tarde.");
        return;
    }
    if (respuesta.status === 422) {
        const error = await respuesta.json().catch(() => ({}));
        alert(typeof error.detail === "string"
            ? error.detail
            : "Revisa los datos: nombre, un correo válido y una contraseña de al menos 8 caracteres.");
        return;
    }
    if (!respuesta.ok) {
        alert(`No se pudo crear la cuenta (el servidor respondió ${respuesta.status}).`);
        return;
    }

    // Cuenta creada: se inicia sesión de inmediato con los mismos datos
    const resultado = await solicitarLogin(email, password);
    campoPassword.value = "";
    cerrarModal("registroModal");
    if (!resultado.ok) {
        alert("Cuenta creada. Inicia sesión para continuar.");
        return;
    }
    establecerSesion(resultado.data, email);
    alert(`¡Cuenta creada! Bienvenido, ${nombreActual}.`);
    cargarProductos();
}

async function cerrarSesion() {
    const token = tokenActual;
    if (token) {
        // Se invalida el token en el servidor. Si falla, la sesión local se cierra igual.
        try {
            await fetch(`${AUTH_URL}/logout`, {
                method: "POST",
                headers: { "Authorization": `Bearer ${token}` }
            });
        } catch (error) {
            console.error("No se pudo avisar al servidor del cierre de sesión:", error);
        }
    }
    cerrarSesionLocal();
    carrito = [];
    guardarCarrito();
    inventario = [];
    renderizarCarrito();
    cargarProductos(); // sin sesión: muestra el aviso de iniciar sesión
}

// ==============================================
// 3. CARGA DE PRODUCTOS DESDE FASTAPI (GATEWAY)
// ==============================================
function mostrarAvisoLogin(contenedor, mensaje = "Debes iniciar sesión para ver el inventario de cervezas.") {
    contenedor.innerHTML = "";
    contenedor.append(
        crearNodo("div", { class: "col-12 text-center py-5" },
            crearNodo("i", { class: "fa fa-lock fa-4x text-muted mb-3" }),
            crearNodo("h4", { class: "text-dark" }, mensaje),
            crearNodo("button", {
                class: "btn btn-auth-solid mt-3", type: "button",
                "data-bs-toggle": "modal", "data-bs-target": "#loginModal"
            }, "Iniciar Sesión")
        )
    );
}

async function cargarProductos(ajustarCarrito = false) {
    let contenedorGrilla = document.getElementById("contenedorProductos");
    
    // Si no estamos en la página de productos, no hacemos la petición (ej: index.html)
    if (!contenedorGrilla) return;
    
    // Si no hay token, pedimos iniciar sesión antes de mostrar el inventario
    if (!tokenActual) {
        mostrarAvisoLogin(contenedorGrilla);
        return;
    }

    try {
        // Hacemos fetch al Gateway enviando el Token Bearer
        const respuesta = await fetch(`${GATEWAY_URL}/productos`, {
            method: "GET",
            headers: {
                "Authorization": `Bearer ${tokenActual}`,
                "Content-Type": "application/json"
            }
        });

        // Sesión vencida o token inválido: se vuelve a pedir el login
        if (respuesta.status === 401) {
            cerrarSesionLocal();
            mostrarAvisoLogin(contenedorGrilla, "Tu sesión expiró. Inicia sesión nuevamente.");
            return;
        }
        if (!respuesta.ok) {
            throw new Error(`El servidor respondió ${respuesta.status}`);
        }

        const datosGateway = await respuesta.json();
        inventario = datosGateway.data; // Tomamos el array "data" que responde backend_api.py

        // Tras un conflicto de stock al pagar, el carrito se recorta a lo que hay disponible
        if (ajustarCarrito) ajustarCarritoAlStock();

        // El stock mostrado descuenta lo que ya está en el carrito
        inventario.forEach(prod => {
            prod.stock -= unidadesEnCarrito(prod.id);
        });

        cargarProductosUI();

    } catch (error) {
        console.error("Error Gateway:", error);
        contenedorGrilla.innerHTML = "";
        contenedorGrilla.append(
            crearNodo("div", { class: "col-12 text-center text-danger py-5" },
                crearNodo("h4", {}, `Error al cargar el inventario: ${error.message}`))
        );
    }
}

// Color de la tarjeta según la categoría del producto (ver PRESENTACION en config.js)
function claseTarjeta(prod) {
    return PRESENTACION.claseTarjetaPorCategoria[prod.categoria] || PRESENTACION.claseTarjetaPorDefecto;
}

function crearTarjetaProducto(prod, admin) {
    const colorStock = prod.stock > 0 ? "text-success" : "text-danger";
    const botones = [
        crearNodo("button", {
            class: `btn btn-accion-solid btn-sm ${admin ? "w-50" : "w-100"} shadow-sm`,
            "data-accion": "anadir", "data-id": prod.id,
            onclick: () => agregarAlCarrito(prod.id)
        }, crearNodo("i", { class: "fa fa-cart-plus" }), " Añadir")
    ];
    // El botón "Stock" solo se muestra a los administradores
    if (admin) {
        botones.push(crearNodo("button", {
            class: "btn btn-accion-outline btn-sm w-50 shadow-sm",
            "data-accion": "stock", "data-id": prod.id,
            onclick: () => editarStock(prod.id)
        }, crearNodo("i", { class: "fa fa-pencil" }), " Stock"));
    }

    return crearNodo("div", { class: "col-md-4" },
        crearNodo("div", { class: `product-card ${claseTarjeta(prod)} shadow-sm position-relative` },
            crearNodo("img", { src: PRESENTACION.imagenProducto(prod.id), alt: prod.nombre }),
            crearNodo("div", { class: "w-100 text-center mt-3" },
                crearNodo("h5", { class: "fw-bold mb-1" }, prod.nombre),
                crearNodo("p", { class: "fw-bold fs-5 mb-2" }, formatearPrecio(prod.precio)),
                crearNodo("small", {
                    class: `fw-bold bg-light px-2 py-1 rounded shadow-sm d-inline-block mb-3 ${colorStock}`
                }, `${prod.stock} Restantes`)
            ),
            crearNodo("div", { class: "w-100 d-flex gap-2 justify-content-center" }, ...botones)
        )
    );
}

// Para comparar sin importar mayúsculas ni tildes ("Música" coincide con "musica")
function normalizarTexto(texto) {
    return String(texto).normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase().trim();
}

// Filtra las tarjetas por nombre o categoría (la llama la barra de búsqueda de la cabecera)
function filtrarProductos(texto) {
    textoBusqueda = String(texto || "");
    // Si los productos aún no se cargaron, el filtro se aplica cuando lleguen
    if (inventario.length > 0) cargarProductosUI();
}

// Dibuja la grilla de productos a partir del arreglo local (sin volver a llamar a FastAPI)
function cargarProductosUI() {
    let contenedorGrilla = document.getElementById("contenedorProductos");
    if(!contenedorGrilla) return;

    const admin = esAdmin();
    const termino = normalizarTexto(textoBusqueda);
    const visibles = termino
        ? inventario.filter(prod => normalizarTexto(`${prod.nombre} ${prod.categoria || ""}`).includes(termino))
        : inventario;

    contenedorGrilla.innerHTML = "";
    if (termino && inventario.length > 0 && visibles.length === 0) {
        contenedorGrilla.append(
            crearNodo("div", { class: "col-12 text-center py-5" },
                crearNodo("i", { class: "fa fa-search fa-3x text-muted mb-3" }),
                crearNodo("h5", { class: "text-dark" }, `No encontramos cervezas para «${textoBusqueda.trim()}».`))
        );
        return;
    }
    visibles.forEach((prod) => {
        contenedorGrilla.append(crearTarjetaProducto(prod, admin));
    });
}

// ==============================================
// 4. STOCK (BACKEND) Y CARRITO (LOCAL)
// ==============================================

// Unidades de un producto que ya están en el carrito (el stock mostrado las descuenta)
function unidadesEnCarrito(idProducto) {
    let item = carrito.find(i => i.id === idProducto);
    return item ? item.cantidad : 0;
}

// Suma unidades al stock en el backend. Devuelve el producto actualizado,
// o null si no se pudo (sesión vencida, sin permiso o producto inexistente).
async function guardarStock(idProducto, cantidad) {
    const respuesta = await fetch(`${GATEWAY_URL}/productos/${encodeURIComponent(idProducto)}/stock`, {
        method: "PATCH",
        headers: {
            "Authorization": `Bearer ${tokenActual}`,
            "Content-Type": "application/json"
        },
        body: JSON.stringify({ cantidad: cantidad })
    });

    if (respuesta.status === 401) {
        cerrarSesionLocal();
        alert("Tu sesión expiró. Inicia sesión nuevamente.");
        cargarProductos();
        return null;
    }
    if (respuesta.status === 403) {
        alert("Solo un administrador puede modificar el stock.");
        return null;
    }
    if (respuesta.status === 404) {
        alert("El producto ya no existe en el inventario.");
        return null;
    }
    if (!respuesta.ok) {
        throw new Error(`El servidor respondió ${respuesta.status}`);
    }
    return await respuesta.json();
}

async function editarStock(idProducto) {
    let producto = inventario.find(p => p.id === idProducto);
    if (!producto) return;

    if (!esAdmin()) {
        alert("Solo un administrador puede modificar el stock.");
        return;
    }

    let entrada = prompt(`¿Cuántas unidades de "${producto.nombre}" deseas añadir al stock actual (${producto.stock})?`);
    if (entrada === null) return; // El usuario canceló

    if (!/^\d+$/.test(entrada.trim()) || parseInt(entrada, 10) <= 0) {
        alert("Por favor, ingresa un número entero mayor a 0.");
        return;
    }
    const cantidad = parseInt(entrada, 10);

    try {
        const actualizado = await guardarStock(idProducto, cantidad);
        if (!actualizado) return; // Ya se avisó el motivo

        // El stock del servidor incluye lo que hay en el carrito, que aquí se descuenta
        producto.stock = actualizado.stock - unidadesEnCarrito(idProducto);
        alert(`¡Stock actualizado! Nuevo stock de ${producto.nombre}: ${producto.stock}`);
        cargarProductosUI();
    } catch (error) {
        console.error("Error al guardar el stock:", error);
        alert(`No se pudo guardar el stock: ${error.message}`);
    }
}

function agregarAlCarrito(idProducto) {
    let producto = inventario.find(p => p.id === idProducto);
    if (producto && producto.stock > 0) {
        producto.stock -= 1;
        let itemEnCarrito = carrito.find(item => item.id === idProducto);
        if (itemEnCarrito) {
            itemEnCarrito.cantidad += 1;
        } else {
            carrito.push({
                id: producto.id,
                nombre: producto.nombre,
                precio: producto.precio,
                cantidad: 1
            });
        }
        guardarCarrito();
        alert(`¡Se añadió 1 "${producto.nombre}" al carro!`);
        cargarProductosUI(); 
    } else {
        alert("¡Lo sentimos! No hay stock disponible de este producto.");
    }
}

function renderizarCarrito() {
    let contenedorCarrito = document.getElementById("contenidoCarrito");
    let totalElemento = document.getElementById("totalCarrito");
    if (!contenedorCarrito || !totalElemento) return; // esta página no tiene carrito

    contenedorCarrito.innerHTML = ""; 
    let total = 0;

    if (carrito.length === 0) {
        contenedorCarrito.append(crearNodo("p", { class: "text-center text-muted" }, "Tu carrito está vacío."));
        totalElemento.textContent = formatearPrecio(0);
        return;
    }

    carrito.forEach((item) => {
        let subtotal = item.precio * item.cantidad; 
        total += subtotal; 

        contenedorCarrito.append(
            crearNodo("div", { class: "d-flex justify-content-between align-items-center border-bottom pb-3 mb-3" },
                crearNodo("div", {},
                    crearNodo("h6", { class: "mb-0 fw-bold" }, item.nombre),
                    crearNodo("small", { class: "text-muted" },
                        `${item.cantidad} unidad(es) x ${formatearPrecio(item.precio)}`)
                ),
                crearNodo("div", { class: "text-end" },
                    crearNodo("span", { class: "fw-bold d-block text-success mb-1" }, formatearPrecio(subtotal)),
                    crearNodo("button", {
                        class: "btn btn-sm btn-outline-danger", type: "button",
                        "data-accion": "quitar", "data-id": item.id,
                        onclick: () => eliminarDelCarrito(item.id)
                    }, crearNodo("i", { class: "fa fa-trash" }), " Quitar 1")
                )
            )
        );
    });
    totalElemento.textContent = formatearPrecio(total);
}

function eliminarDelCarrito(idProducto) {
    let itemIndex = carrito.findIndex(p => p.id === idProducto);
    if (itemIndex !== -1) {
        let item = carrito[itemIndex];
        item.cantidad -= 1;
        if (item.cantidad === 0) {
            carrito.splice(itemIndex, 1);
        }
        guardarCarrito();
        let productoInventario = inventario.find(p => p.id === idProducto);
        if (productoInventario) {
            productoInventario.stock += 1;
        }
        renderizarCarrito();
        cargarProductosUI();
    }
}

// ==============================================
// 5. PEDIDOS (BACKEND -> COLA STOMP)
// ==============================================

// Recorta el carrito al stock real del servidor (se llama con 'inventario' recién cargado,
// todavía sin descontar el carrito) y quita las líneas que ya no se pueden surtir.
function ajustarCarritoAlStock() {
    carrito = carrito.filter(item => {
        let producto = inventario.find(p => p.id === item.id);
        if (!producto) return false;
        item.cantidad = Math.min(item.cantidad, producto.stock);
        return item.cantidad > 0;
    });
    guardarCarrito();
}

// Envía el carrito como pedido. El backend reserva el stock y lo publica en la cola.
async function pagarAhora() {
    if (pagando) return;
    if (carrito.length === 0) {
        alert("Tu carrito está vacío.");
        return;
    }
    if (!tokenActual) {
        alert("Debes iniciar sesión para pagar.");
        return;
    }

    pagando = true;
    const boton = document.getElementById("btnPagar");
    if (boton) boton.disabled = true;

    try {
        const respuesta = await fetch(`${GATEWAY_URL}/pedidos`, {
            method: "POST",
            headers: {
                "Authorization": `Bearer ${tokenActual}`,
                "Content-Type": "application/json"
            },
            body: JSON.stringify({
                items: carrito.map(item => ({ producto_id: item.id, cantidad: item.cantidad }))
            })
        });

        if (respuesta.status === 401) {
            cerrarSesionLocal();
            alert("Tu sesión expiró. Inicia sesión nuevamente para pagar.");
            cargarProductos();
            return;
        }
        if (respuesta.status === 403) {
            alert("Tu cuenta no tiene permiso para realizar compras.");
            return;
        }
        if (respuesta.status === 409 || respuesta.status === 404) {
            const error = await respuesta.json().catch(() => ({}));
            await cargarProductos(true);
            renderizarCarrito();
            alert(`No se pudo completar el pedido: ${error.detail || "el stock cambió"}. ` +
                  "Ajustamos tu carrito a las unidades disponibles; revísalo e inténtalo de nuevo.");
            return;
        }
        if (respuesta.status === 503) {
            alert("El sistema de pedidos no está disponible en este momento. " +
                  "Tu carrito se conservó; intenta nuevamente en unos minutos.");
            return;
        }
        if (!respuesta.ok) {
            throw new Error(`El servidor respondió ${respuesta.status}`);
        }

        const pedido = await respuesta.json();
        carrito = [];
        guardarCarrito();
        renderizarCarrito();

        const panel = document.getElementById("carritoOffcanvas");
        const offcanvas = panel ? bootstrap.Offcanvas.getInstance(panel) : null;
        if (offcanvas) offcanvas.hide();

        alert(`¡Pedido ${pedido.id} recibido! Total: ${formatearPrecio(pedido.monto)}`);
        cargarProductos(); // El stock ya se descontó en el servidor

    } catch (error) {
        console.error("Error al crear el pedido:", error);
        alert(`No se pudo enviar el pedido: ${error.message}`);
    } finally {
        pagando = false;
        if (boton) boton.disabled = false;
    }
}

// ==============================================
// 6. HISTORIAL DE PEDIDOS ("Mis pedidos" en la cabecera)
// ==============================================
const ETIQUETAS_ESTADO = { recibido: "Recibido" };

function formatearFecha(iso) {
    const fecha = new Date(iso);
    return isNaN(fecha) ? "" : fecha.toLocaleString("es-CL", { dateStyle: "medium", timeStyle: "short" });
}

function crearTarjetaPedido(pedido) {
    return crearNodo("div", { class: "border-bottom pb-3 mb-3" },
        crearNodo("div", { class: "d-flex justify-content-between align-items-center" },
            crearNodo("h6", { class: "fw-bold mb-0" }, `Pedido N° ${pedido.id}`),
            crearNodo("span", { class: "fw-bold" }, formatearPrecio(pedido.monto))
        ),
        crearNodo("small", { class: "text-muted d-block mb-2" },
            `${formatearFecha(pedido.fecha)} · ${ETIQUETAS_ESTADO[pedido.estado] || pedido.estado}`),
        crearNodo("ul", { class: "mb-0 ps-3" },
            ...pedido.items.map(item => crearNodo("li", {},
                `${item.cantidad} × ${item.nombre} (${formatearPrecio(item.precio_unitario)} c/u)`)))
    );
}

function mostrarEnLista(lista, texto, clase = "text-muted") {
    lista.innerHTML = "";
    lista.append(crearNodo("p", { class: `text-center ${clase} mb-0` }, texto));
}

async function cargarMisPedidos() {
    const lista = document.getElementById("listaPedidos");
    if (!lista) return;
    if (!tokenActual) {
        mostrarEnLista(lista, "Inicia sesión para ver tus pedidos.");
        return;
    }
    mostrarEnLista(lista, "Cargando tus pedidos...");

    try {
        const respuesta = await fetch(`${GATEWAY_URL}/pedidos`, {
            method: "GET",
            headers: { "Authorization": `Bearer ${tokenActual}` }
        });
        if (respuesta.status === 401) {
            cerrarSesionLocal();
            mostrarEnLista(lista, "Tu sesión expiró. Inicia sesión nuevamente.");
            return;
        }
        if (respuesta.status === 403) {
            mostrarEnLista(lista, "Tu cuenta no tiene permiso para ver pedidos.", "text-danger");
            return;
        }
        if (!respuesta.ok) {
            throw new Error(`El servidor respondió ${respuesta.status}`);
        }

        const { data } = await respuesta.json();
        if (data.length === 0) {
            mostrarEnLista(lista, "Aún no tienes pedidos.");
            return;
        }
        lista.innerHTML = "";
        data.forEach(pedido => lista.append(crearTarjetaPedido(pedido)));
    } catch (error) {
        console.error("Error al cargar los pedidos:", error);
        mostrarEnLista(lista, `No se pudieron cargar tus pedidos: ${error.message}`, "text-danger");
    }
}

// Al cargar cualquier página se recupera la sesión y el carrito de la página anterior
restaurarSesion();

// Si la pestaña estuvo oculta (o el equipo suspendido), el navegador pudo retrasar el temporizador:
// al volver a verla se comprueba si la sesión ya venció.
document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") verificarVencimiento();
});