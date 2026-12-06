// ==============================================
// LAYOUT COMPARTIDO: cabecera, menú, pie de página y modales
// Cada página solo declara en <body data-pagina="..."> cuál es. Este archivo inserta lo común,
// así que un cambio en la cabecera o en los modales se hace aquí y vale para todas las páginas.
// ==============================================
(function () {
    const MENU = [
        { id: "productos", href: "productos.html", texto: "Productos" },
        { id: "eventos", href: "eventos.html", texto: "Eventos" },
        { id: "soporte", href: "soporte.html", texto: "Soporte" }
    ];

    function escaparHtml(texto) {
        return String(texto)
            .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
            .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
    }

    // --- Botones de sesión (y carrito en la página de productos) ---------------------------
    function contenidoZonaSesion(pagina, sesion) {
        const enProductos = pagina === "productos";
        // En productos los botones son más compactos: en pantallas chicas solo se ve el ícono
        const claseBoton = enProductos ? "px-2 px-md-3 py-2" : "px-3 py-2";
        const texto = (t) => enProductos ? `<span class="d-none d-lg-inline ms-1"> ${t}</span>` : ` ${t}`;
        const icono = (i) => enProductos ? `<i class="fa ${i}"></i>` : `<i class="fa ${i} me-1"></i>`;

        let html;
        if (sesion) {
            const saludo = `Hola, ${escaparHtml(sesion.nombre || sesion.username)}`;
            html = `
                <span class="fw-bold align-self-center text-dark ${enProductos ? "d-none d-lg-inline " : ""}me-2">${saludo}</span>
                <button id="btnMisPedidos" class="btn btn-auth-solid shadow-sm ${claseBoton}" type="button" data-bs-toggle="modal" data-bs-target="#pedidosModal">
                    ${icono("fa-list-alt")}${texto("Mis pedidos")}
                </button>
                <button id="btnCerrarSesion" class="btn btn-auth-outline shadow-sm ${claseBoton}" type="button">
                    ${icono("fa-sign-out")}${texto("Cerrar Sesión")}
                </button>`;
        } else {
            html = `
                <button class="btn btn-auth-outline shadow-sm ${claseBoton}" data-bs-toggle="modal" data-bs-target="#loginModal">
                    ${icono("fa-sign-in")}${texto("Iniciar Sesión")}
                </button>
                <button class="btn btn-auth-solid shadow-sm ${claseBoton}" data-bs-toggle="modal" data-bs-target="#registroModal">
                    ${icono("fa-user-plus")}${texto("Registro")}
                </button>`;
        }
        if (enProductos) {
            html += `
                <button class="btn btn-accion-solid d-flex align-items-center shadow-sm py-2 px-3" type="button" data-bs-toggle="offcanvas" data-bs-target="#carritoOffcanvas" onclick="renderizarCarrito()">
                    <i class="fa fa-shopping-cart me-1"></i><span class="d-none d-lg-inline ms-1"> Carrito</span>
                </button>`;
        }
        return html;
    }

    function cabecera(pagina, sesion) {
        const enInicio = pagina === "inicio";
        const espaciado = enInicio ? "" : " mb-3 mb-md-0";
        const contenidoLogo = `
                    <img src="img/Logo.png" alt="Logo Craft & Beer" class="logo-circle shadow-sm">
                    <h1 class="m-0 fw-bold display-6 text-dark tracking-wide">Craft & Beer</h1>`;
        // En el inicio el logo no es un enlace (ya estás en esa página)
        const logo = enInicio
            ? `<div class="d-inline-flex align-items-center gap-3">${contenidoLogo}
                </div>`
            : `<a href="index.html" class="d-inline-flex align-items-center gap-3 text-decoration-none">${contenidoLogo}
                </a>`;

        const botonesMenu = MENU.map((p) => p.id === pagina
            ? `<button class="btn nav-btn btn-activo px-5 py-2 shadow-sm" disabled>${p.texto}</button>`
            : `<a href="${p.href}" class="btn nav-btn px-5 py-2 shadow-sm">${p.texto}</a>`
        ).join("\n            ");

        return `
    <!-- Cabecera -->
    <header class="container-fluid pt-3 pb-1">
        <div class="row align-items-center">
            <div class="col-md-4${espaciado}">
                ${logo}
            </div>

            <div class="col-md-4${espaciado} d-flex justify-content-center">
                <div class="input-group w-75 shadow-sm">
                    <input type="text" id="barraBusqueda" class="form-control barra-busqueda text-start ps-3" placeholder="Barra de búsqueda" autocomplete="off" aria-label="Buscar cervezas">
                </div>
            </div>

            <div id="zonaSesion" class="col-md-4 d-flex justify-content-end gap-2 pe-4">${contenidoZonaSesion(pagina, sesion)}
            </div>
        </div>
    </header>

    <div class="divisor-principal"></div>

    <nav class="container-fluid mb-4">
        <div class="d-flex justify-content-center gap-4">
            ${botonesMenu}
        </div>
    </nav>

    <div class="divisor-principal"></div>
`;
    }

    function pie() {
        return `
    <footer class="container-fluid footer-custom mt-4">
        <div class="row text-center text-md-start align-items-center pb-2">
            <div class="col-md-2 mb-2 mb-md-0">
                <h6 class="mb-0 fw-bold">Craft & Beer</h6>
            </div>
            <div class="col-md-3 mb-2 mb-md-0">
                <p class="mb-0"><i class="fa fa-map-marker me-2"></i>Santiago, Antonio Varas</p>
            </div>
            <div class="col-md-3 mb-2 mb-md-0">
                <p class="mb-0"><i class="fa fa-phone me-2"></i>+56 9 6767 6767</p>
            </div>
            <div class="col-md-2 mb-2 mb-md-0">
                <p class="mb-0"><i class="fa fa-instagram me-2"></i>@Craft & Beer</p>
            </div>
            <div class="col-md-2 text-md-end text-center">
                <h6 class="mb-0 fw-bold"><i class="fa fa-copyright"></i> 2026</h6>
            </div>
        </div>
    </footer>
`;
    }

    function modales(pagina) {
        // En productos el borde del encabezado de los modales usa el color de la paleta; en las demás páginas, el amarillo de Bootstrap
        const encabezado = pagina === "productos"
            ? 'class="modal-header border-bottom" style="border-bottom: 2px solid var(--borde-general) !important;"'
            : 'class="modal-header border-bottom border-warning"';
        return `
    <!-- Modal Iniciar Sesión -->
    <div class="modal fade" id="loginModal" tabindex="-1" aria-labelledby="loginModalLabel" aria-hidden="true">
        <div class="modal-dialog modal-dialog-centered">
            <div class="modal-content modal-content-custom shadow">
                <div ${encabezado}>
                    <h5 class="modal-title fw-bold text-dark" id="loginModalLabel"><i class="fa fa-sign-in me-2"></i>Bienvenido de nuevo</h5>
                    <button type="button" class="btn-close" data-bs-dismiss="modal" aria-label="Close"></button>
                </div>
                <div class="modal-body p-4">
                    <form onsubmit="iniciarSesion(event)">
                        <div class="mb-3">
                            <label for="loginEmail" class="form-label fw-bold">Correo Electrónico:</label>
                            <input type="email" class="form-control input-modal py-2" id="loginEmail" placeholder="usuario@ejemplo.com" required>
                        </div>
                        <div class="mb-4">
                            <label for="loginPassword" class="form-label fw-bold">Contraseña:</label>
                            <input type="password" class="form-control input-modal py-2" id="loginPassword" placeholder="********" required>
                        </div>
                        <button type="submit" class="btn btn-auth-solid w-100 py-2 fs-5 shadow-sm">
                            Ingresar <i class="fa fa-arrow-right ms-2"></i>
                        </button>
                    </form>
                </div>
            </div>
        </div>
    </div>

    <!-- Modal Registro -->
    <div class="modal fade" id="registroModal" tabindex="-1" aria-labelledby="registroModalLabel" aria-hidden="true">
        <div class="modal-dialog modal-dialog-centered">
            <div class="modal-content modal-content-custom shadow">
                <div ${encabezado}>
                    <h5 class="modal-title fw-bold text-dark" id="registroModalLabel"><i class="fa fa-user-plus me-2"></i>Únete a Craft & Beer</h5>
                    <button type="button" class="btn-close" data-bs-dismiss="modal" aria-label="Close"></button>
                </div>
                <div class="modal-body p-4">
                    <form onsubmit="registrarse(event)">
                        <div class="mb-3">
                            <label for="regNombre" class="form-label fw-bold">Nombre Completo:</label>
                            <input type="text" class="form-control input-modal py-2" id="regNombre" placeholder="Ej: Nicolas Medina" required>
                        </div>
                        <div class="mb-3">
                            <label for="regEmail" class="form-label fw-bold">Correo Electrónico:</label>
                            <input type="email" class="form-control input-modal py-2" id="regEmail" placeholder="usuario@ejemplo.com" required>
                        </div>
                        <div class="mb-4">
                            <label for="regPassword" class="form-label fw-bold">Contraseña:</label>
                            <input type="password" class="form-control input-modal py-2" id="regPassword" placeholder="Crea una contraseña segura" minlength="8" required>
                        </div>
                        <button type="submit" class="btn btn-auth-solid w-100 py-2 fs-5 shadow-sm">
                            Crear Cuenta <i class="fa fa-check ms-2"></i>
                        </button>
                    </form>
                </div>
            </div>
        </div>
    </div>

    <!-- Modal Mis pedidos -->
    <div class="modal fade" id="pedidosModal" tabindex="-1" aria-labelledby="pedidosModalLabel" aria-hidden="true">
        <div class="modal-dialog modal-dialog-centered modal-dialog-scrollable">
            <div class="modal-content modal-content-custom shadow">
                <div ${encabezado}>
                    <h5 class="modal-title fw-bold text-dark" id="pedidosModalLabel"><i class="fa fa-list-alt me-2"></i>Mis pedidos</h5>
                    <button type="button" class="btn-close" data-bs-dismiss="modal" aria-label="Close"></button>
                </div>
                <div class="modal-body p-4" id="listaPedidos"></div>
            </div>
        </div>
    </div>
`;
    }

    // --- Montaje en la página ----------------------------------------------------------------
    function montar() {
        const pagina = document.body.dataset.pagina || "";
        const sesionActual = () => (typeof obtenerSesion === "function" ? obtenerSesion() : null);

        document.body.insertAdjacentHTML("afterbegin", cabecera(pagina, sesionActual()));
        document.body.insertAdjacentHTML("beforeend", pie() + modales(pagina));

        const zona = document.getElementById("zonaSesion");
        // El botón de cerrar sesión se crea y se destruye al cambiar la sesión: se escucha en la zona
        zona.addEventListener("click", (evento) => {
            if (evento.target.closest("#btnCerrarSesion") && typeof cerrarSesion === "function") cerrarSesion();
            if (evento.target.closest("#btnMisPedidos") && typeof cargarMisPedidos === "function") cargarMisPedidos();
        });

        // Barra de búsqueda: en productos filtra al escribir; en las demás páginas, Enter lleva a productos
        const buscador = document.getElementById("barraBusqueda");
        const consulta = new URLSearchParams(window.location.search).get("q") || "";
        if (consulta) buscador.value = consulta;
        if (pagina === "productos") {
            if (consulta && typeof filtrarProductos === "function") filtrarProductos(consulta);
            buscador.addEventListener("input", () => {
                if (typeof filtrarProductos === "function") filtrarProductos(buscador.value);
            });
        } else {
            buscador.addEventListener("keydown", (evento) => {
                if (evento.key !== "Enter") return;
                const texto = buscador.value.trim();
                window.location.href = "productos.html" + (texto ? "?q=" + encodeURIComponent(texto) : "");
            });
        }
        // Cuando la sesión cambia (login, registro, logout o sesión vencida) se redibujan los botones
        document.addEventListener("sesion-cambiada", () => {
            zona.innerHTML = contenidoZonaSesion(pagina, sesionActual());
        });
    }

    // Se expone para poder probar las plantillas
    window.CraftLayout = { cabecera, pie, modales, contenidoZonaSesion };

    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", montar);
    } else {
        montar();
    }
})();