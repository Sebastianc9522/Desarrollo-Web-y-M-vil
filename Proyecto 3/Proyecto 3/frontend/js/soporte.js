// ==============================================
// PÁGINA DE SOPORTE
// - Formulario de contacto: envía el mensaje al backend (hay que haber iniciado sesión).
// - Si el usuario es administrador, muestra debajo los mensajes recibidos.
// Usa las funciones de sesión de productos.js (obtenerSesion, esAdmin, cerrarSesionLocal...).
// ==============================================
(function () {
    const formulario = document.getElementById("formSoporte");
    if (!formulario) return;

    const aviso = document.getElementById("avisoSoporte");
    const panelAdmin = document.getElementById("panelSoporteAdmin");
    const listaAdmin = document.getElementById("listaMensajesSoporte");
    const campoEmail = document.getElementById("email");
    const campoAsunto = document.getElementById("asunto");
    const campoMensaje = document.getElementById("comment");
    const botonEnviar = document.getElementById("btnEnviarSoporte");
    let enviando = false;

    function abrirLogin() {
        const modal = document.getElementById("loginModal");
        if (modal) bootstrap.Modal.getOrCreateInstance(modal).show();
    }

    // --- Lista de mensajes recibidos (solo administradores) ------------------------------------
    function crearTarjetaMensaje(mensaje) {
        return crearNodo("div", { class: "border-bottom pb-3 mb-3" },
            crearNodo("h6", { class: "fw-bold mb-1" }, mensaje.asunto),
            crearNodo("small", { class: "text-muted d-block mb-2" },
                `${mensaje.email} · ${mensaje.usuario} · ${formatearFecha(mensaje.fecha)}`),
            crearNodo("p", { class: "mb-0", style: "white-space: pre-wrap;" }, mensaje.mensaje)
        );
    }

    async function cargarMensajes() {
        mostrarEnLista(listaAdmin, "Cargando mensajes...");
        try {
            const respuesta = await fetch(`${GATEWAY_URL}/soporte`, {
                method: "GET",
                headers: { "Authorization": `Bearer ${tokenActual}` }
            });
            if (respuesta.status === 401) {
                cerrarSesionLocal();
                return;
            }
            if (respuesta.status === 403) {
                mostrarEnLista(listaAdmin, "No tienes permiso para ver los mensajes.", "text-danger");
                return;
            }
            if (!respuesta.ok) throw new Error(`El servidor respondió ${respuesta.status}`);

            const { data } = await respuesta.json();
            if (data.length === 0) {
                mostrarEnLista(listaAdmin, "Aún no hay mensajes.");
                return;
            }
            listaAdmin.innerHTML = "";
            data.forEach(mensaje => listaAdmin.append(crearTarjetaMensaje(mensaje)));
        } catch (error) {
            console.error("Error al cargar los mensajes:", error);
            mostrarEnLista(listaAdmin, `No se pudieron cargar los mensajes: ${error.message}`, "text-danger");
        }
    }

    // --- Estado de la página según la sesión ----------------------------------------------------
    function actualizarVista() {
        const sesion = obtenerSesion();
        aviso.classList.toggle("d-none", sesion !== null);
        // Si inició sesión con su correo, se sugiere para que lo confirme
        if (sesion && !campoEmail.value && sesion.username.includes("@")) campoEmail.value = sesion.username;

        if (esAdmin()) {
            panelAdmin.classList.remove("d-none");
            cargarMensajes();
        } else {
            panelAdmin.classList.add("d-none");
        }
    }

    // --- Envío del formulario -------------------------------------------------------------------
    formulario.addEventListener("submit", async (evento) => {
        evento.preventDefault();
        if (enviando) return;
        if (!obtenerSesion()) {
            alert("Debes iniciar sesión para enviar tu mensaje.");
            abrirLogin();
            return;
        }

        enviando = true;
        botonEnviar.disabled = true;
        try {
            const respuesta = await fetch(`${GATEWAY_URL}/soporte`, {
                method: "POST",
                headers: {
                    "Authorization": `Bearer ${tokenActual}`,
                    "Content-Type": "application/json"
                },
                body: JSON.stringify({
                    email: campoEmail.value.trim(),
                    asunto: campoAsunto.value.trim(),
                    mensaje: campoMensaje.value.trim()
                })
            });

            if (respuesta.status === 401) {
                cerrarSesionLocal();
                alert("Tu sesión expiró. Inicia sesión nuevamente para enviar tu mensaje.");
                return;
            }
            if (respuesta.status === 403) {
                alert("Tu cuenta no tiene permiso para enviar mensajes.");
                return;
            }
            if (respuesta.status === 422) {
                const error = await respuesta.json().catch(() => ({}));
                alert(typeof error.detail === "string"
                    ? error.detail
                    : "Revisa los datos: un correo válido, un asunto y un mensaje.");
                return;
            }
            if (respuesta.status === 429) {
                alert("Ya enviaste varios mensajes en la última hora. Intenta nuevamente más tarde.");
                return;
            }
            if (!respuesta.ok) throw new Error(`El servidor respondió ${respuesta.status}`);

            const resultado = await respuesta.json();
            alert(`¡Mensaje enviado! Tu consulta quedó registrada con el N° ${resultado.id}. Te responderemos a la brevedad.`);
            campoAsunto.value = "";
            campoMensaje.value = "";
            if (esAdmin()) cargarMensajes();
        } catch (error) {
            console.error("Error al enviar el mensaje:", error);
            alert(`No se pudo enviar el mensaje: ${error.message}`);
        } finally {
            enviando = false;
            botonEnviar.disabled = false;
        }
    });

    // Si se llegó desde "Más información" de un evento, el asunto viene escrito
    const asuntoSugerido = new URLSearchParams(window.location.search).get("asunto");
    if (asuntoSugerido) {
        campoAsunto.value = asuntoSugerido.slice(0, 120);
        campoMensaje.focus();
    }

    document.addEventListener("sesion-cambiada", actualizarVista);
    actualizarVista();
})();
