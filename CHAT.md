# Dot Chat · Mensajería Multiagente para Equipos de Código

Una instalación sirve para todos tus repositorios Git. La aplicación abre una **interfaz moderna estilo Telegram / WhatsApp** en ventana nativa de escritorio (sin dependencias externas, servida localmente en `127.0.0.1` con token efímero de sesión y SSE en tiempo real). El historial y la bóveda de APIs cifrada con **Windows DPAPI** se guardan localmente en `~/.dotchat`. Todo cambio formal de código sigue gobernado por el motor de AI Dot Team Kit 1.1.1.

## Abrir la aplicación

1. En Windows con Python 3.11+, abre **Chat.pyw** o ejecuta `python -B -m dotchat --repo RUTA`.
2. Pulsa **＋ Vincular proyecto Git** y elige cualquier carpeta de código o repositorio Git. Si el repositorio aún no tenía la rama `team-state`, Dot Chat lo inspecciona e incorpora automáticamente en 1 clic, añadiendo un equipo inicial gratuito (*Sofía ✨*, *Iria 👩‍💻* y *Brais 🔍*).
3. Pulsa **🔑 APIs** arriba a la izquierda para pegar una clave gratuita (\$0, sin tarjeta) de **OpenRouter**, **Google Gemini (AI Studio)** o **Groq**, o usa **Ollama** en local sin clave. Todos los agentes usan por defecto **Gratuito por defecto (Auto-Fallback)**, y al hacer clic en cualquier agente puedes asignarle su propia API (**DeepSeek**, **OpenAI**, **Anthropic**, **Custom OpenAI URL**, etc.) y probar su conexión en vivo.
4. Escribe con naturalidad en el chat:
   - Usa **@nombre** para dirigirte a un agente o **@equipo** para iniciar un debate entre todos los especialistas del grupo.
   - Si un agente menciona a otro compañero (`@Brais, ¿cómo ves este caso?`), el coordinador cede la palabra automáticamente (con tope configurable de relevos).
   - Escribe **#ruta/archivo.py** (o usa el botón `＋`) para adjuntar archivos reales del repositorio al contexto de conversación.
   - Cambia entre los temas **✨ Pastel**, **💙 Telegram** y **🌙 Oscuro** desde el botón superior.
5. Para cambios controlados en código, pulsa **🚀 Nueva mejora** (o **🔍 Revisar repo** y luego **Preparar mejora**). Admite archivos de código y web (`.py`, `.ts`, `.js`, `.html`, `.css`, `.json`, `.md`, `.sql`, etc.) de hasta 96 KB, tanto con archivo completo como mediante bloques `SEARCH / REPLACE`. Examina el diff coloreado directamente en la tarjeta del chat antes de confirmar.
6. Una vez aprobada la revisión independiente, integra la rama `chat/CHAT-...` conservando su SHA y pulsa **Verificar integración** en el panel derecho.

```powershell
python -m tkinter
python -B dotkit.pyz validate --repo C:\Proyectos\Importador
python -B -m dotchat --repo C:\Proyectos\Importador
python -B -m unittest discover -s tests -v
```

El directorio predeterminado de datos es `~/.dotchat`. Puedes indicar otro con `--data RUTA_PRIVADA`. Mantén una sesión y una ubicación por instalación. Guarda esa carpeta fuera de los repositorios y sin sincronizar. No hace falta crear Dots personales. No hay una conexión automática con la identidad ni la memoria de Dekaz.

### Consulta al equipo en cualquier proyecto

En un grupo sin tarea activa, una petición general de mejora abre una consulta de tres intervenciones. El kit usa las competencias previstas en el proyecto y su plan vigente. Selecciona un participante de ejecución y otro del perfil habilitado para verificar. Si falta uno, señala el perfil. Puedes reutilizar agentes del catálogo. El mismo flujo sirve para proyectos existentes y nuevos, incluso si sus participantes usan distintos proveedores. Las tres intervenciones cuentan para el presupuesto y pueden generar costes según las conexiones elegidas.

1. El responsable pregunta a quien revisa. La consulta queda vinculada al commit de la rama de integración.
2. El revisor recibe un informe de inspección local y la pregunta anterior. El chat muestra la ruta, línea, versión y tamaño de la muestra. Se examinan hasta 32 archivos de código versionados de hasta 64 000 bytes cada uno, sin ejecutar el proyecto. Se excluyen rutas sensibles, dependencias habituales, enlaces y cambios sin confirmar. Las reglas detectan, entre otros indicios, valores mutables predeterminados en Python y marcas de trabajo pendiente en distintos lenguajes. La muestra no constituye una auditoría completa.
3. El responsable recibe la respuesta del revisor y resume una propuesta. Si el adaptador admite el archivo, **Preparar mejora** rellena el formulario con el hallazgo local. Revisa y ajusta los criterios antes de autorizar el equipo. Si cambia la versión, vuelve a solicitar la consulta. La revisión formal del cambio requiere el SHA de la entrega posterior.

Los conectores reciben la petición de esa ronda, sus intervenciones, el identificador corto de versión y descripciones generadas por las reglas. Las rutas detectadas y el contenido de los archivos se quedan en el equipo durante esta consulta. El modo **bridge** conserva su operador manual. **Reintentar** retoma la intervención fallida con las mismas identidades. **Detener** cancela la continuación. Usa **Consultar al equipo** cuando tu frase libre no active el flujo.

### Si no recibes respuesta

Comprueba qué agente y proveedor aparecen sobre el cuadro de texto. Fuera de la consulta al equipo, en una conversación sin menciones se elige al responsable de un turno vinculado o al primer participante de desarrollo disponible. Si no lo hay, responde el primer miembro del grupo. Las menciones y las respuestas directas tienen preferencia sobre la consulta automática. Una mención desconocida bloquea el envío. Cuando hay un turno de trabajo pendiente, se conserva la aclaración para el siguiente paso seguro.

Si falla la llamada, el chat muestra el motivo. **Reintentar** vuelve a enviar el último mensaje sin respuesta en el mismo grupo y conserva su número. Cada nueva llamada consume presupuesto. Si está detenido, comprueba que el trabajo anterior ha terminado y pulsa **Reanudar**. Si se agotó el tiempo de una conversación sin tarea, pulsa **Nuevo debate**. El modo **bridge** espera al operador externo y no responde automáticamente. Para conversar directamente, selecciona un agente con una conexión de proveedor configurada. La conversación por sí sola no escribe en el repositorio.

## Proveedores y privacidad

El operador elige el destino antes de enviar una mención. Usa variables de entorno del usuario o un gestor de secretos que las inyecte en el proceso. Reinicia la aplicación después de configurar una conexión. Un alias identifica una conexión reutilizable. Nunca escribas claves en el historial, el modelo ni los documentos. El [ejemplo de ficha](dotchat/example.json) solo contiene metadatos.

| Proveedor | Alias DEFAULT | Modelo y alcance |
|---|---|---|
| openrouter | OPENROUTER_API_KEY | Identificador del proveedor. El ejemplo usa openrouter/free. |
| openai | OPENAI_API_KEY | Modelo compatible con Chat Completions y max_tokens. |
| groq | GROQ_API_KEY | Modelo compatible con su API de chat. |
| ollama | Sin clave | Modelo ya instalado en 127.0.0.1, puerto 11434. |
| lobehub | LOBEHUB_API_KEY | Instalación local 2.3.7 en el puerto 3210. Formato agente/proveedor/modelo. |
| bridge | Sin clave de red | Intercambio supervisado con ejecuciones externas independientes, descrito debajo. |

Un segundo alias, por ejemplo **EQUIPO**, busca OPENROUTER_EQUIPO_API_KEY en OpenRouter. Los nombres de proveedor tienen destinos fijos. No hay redirecciones ni ejecución de comandos de modelos. Las llamadas a servicios externos pueden generar costes según la cuenta. No se activa ningún servicio de pago durante el arranque.

Cada invocación recibe sus instrucciones, datos de la tarea y hasta 24 eventos recientes del grupo, con mensajes acotados y la referencia de respuesta. Los agentes operativos reciben además el archivo elegido y, en revisión, el diff. Los invitados pueden leer lo que se haya escrito en el grupo. No compartas contenido confidencial con un proveedor sin autorización. El filtro de claves conocidas no detecta todos los secretos.

El adaptador es interno al proceso de escritorio. No abre puertos. Se apoya en la cuenta local y en el acceso privado a su directorio de datos. Las identidades estables se asignan en el catálogo, con un ID de ejecución distinto y, cuando existe, el ID de petición del proveedor. El operador es de confianza. Una persona con acceso a la misma cuenta o a la base de datos podría alterar los recibos. No lo uses en una máquina multiusuario sin aislar las cuentas. En Windows las credenciales de turno se protegen mediante DPAPI. En otros sistemas protege el directorio privado con los permisos del usuario. El historial y las propuestas se almacenan en texto local. No compartas la base de datos.

## Trabajo permitido

- La versión inicial vincula exclusivamente proyectos locales. Si hay estado compartido remoto, usa la CLI con el mismo remoto autorizado. El chat no publica `team-state`.
- Una tarea, un escritor y un archivo ordinario ya confirmado de hasta 12 000 bytes. Admite .py, .json, .md o .txt y rutas sencillas sin carpetas ocultas. El operador elige el archivo antes del turno. El modelo devuelve contenido, nunca rutas ni comandos. Se usa un índice temporal y una rama chat/CHAT-… con actualización condicional. No se cambia el checkout ni el índice de trabajo.
- La aplicación compila Python sin ejecutarlo, analiza JSON o comprueba el texto. No confundir estas comprobaciones con las pruebas funcionales específicas del proyecto. Los comandos de pruebas adicionales deben ejecutarse en un entorno autorizado por el revisor. La identidad del dictamen queda fijada. No se puede reasignar editando una conversación.
- El presupuesto del catálogo mide coste relativo. El cliente reserva por adelantado la salida de cada intervención y limita llamadas, operaciones del adaptador y duración. Por defecto son 12 intervenciones, 600 segundos, 1 500 tokens de salida por llamada y 18 000 reservados en total. A partir de 64 operaciones no se reclama otro turno. Las consultas de estado no consumen llamadas al modelo. La API de LobeHub y el puente no garantizan el máximo de salida. El uso declarado puede incluir entrada. No se deduce un importe monetario. Los fallos consumen reserva. **Nuevo debate** empieza otra ronda solo sin trabajo activo.

## Detener y recuperar

**Detener** bloquea nuevas intervenciones, vacía la cola, termina y espera al hijo local e invalida el turno propio. Si LobeHub ha devuelto ID, se intenta cancelar y verificar su estado. El cierre de la conexión HTTP no demuestra la cancelación remota. Un trabajo externo que siga vivo debe detenerse con su operador. La aplicación distingue la parada local de una ejecución externa pendiente.

Al reiniciar se carga el historial sin reenviar llamadas. Una operación de Git del kit cuya respuesta se perdió conserva la carga y la clave originales. Usa **Recuperar operación** para repetir exactamente esa solicitud. Si hay conflicto, comprueba el estado real antes de continuar. Solo pulsa **Reanudar** si has confirmado la parada de la ejecución anterior. El cliente reconcilia y vuelve a validar. Una propuesta perdida por interrupción permanece en el historial cuando se recibió. Comprueba también las ramas chat/ antes de intentar otra entrega. Un cambio de alcance exige pausa y planificación explícita. No hay cancelación definitiva de una tarea congelada ni migración silenciosa.

Tras dos dictámenes de rechazo, el chat detiene la mejora. Cuenta las revisiones rechazadas de esa tarea en el estado canónico, incluso tras reiniciar. Los fallos técnicos se contabilizan aparte. El motor portátil conserva sus límites anteriores. No uses otros clientes para sortear esta pausa. No cambies de revisor.

## Puente supervisado y pruebas

El modo **bridge** sirve para sesiones coordinadas por un operador de confianza. No inicia Codex ni se conecta por sí solo a una suscripción. Cada llamada deposita un archivo `RUN.request` privado con run, model, prompt y max_tokens. El operador entrega únicamente ese encargo al agente designado. El agente escribe atómicamente `RUN.response` en UTF-8, una sola línea JSON con el mismo run, un identificador request distinto y text con su respuesta real. Para tareas operativas, text codifica el JSON que el encargo solicita. La cuenta local controla el acceso. No se entrega el secreto de Git al modelo. No reutilices un recibo ni mezcles directorios entre usuarios.

La prueba de aceptación en un importador temporal usó dos ejecuciones diferenciadas de Codex mediante este puente, cuatro intervenciones, una aclaración del operador, una rama aislada y revisión del commit `6ef46a8`. El revisor probó siete valores, incluidos decimales. Se comprobó que el cierre fallaba antes de integrar. [Historial de ese ensayo](examples/conversacion.html). El transporte de OpenRouter no pudo salir a la red en el entorno de desarrollo. No se validaron dos proveedores distintos ni una instancia de LobeHub. Las pruebas en test_chat.py usan respuestas de prueba con SQLite, Git y procesos locales reales.

## Decisión de arquitectura

Se examinó [LobeHub v2.3.7](https://github.com/lobehub/lobehub/tree/a75ad3d15cb848a7153b838821a66bf209163da4). La licencia Community se basa en Apache 2.0 con condiciones adicionales sobre derivados. Los esquemas de grupos y agentes, la documentación de equipos y las rutas de runs acreditan persistencia, proveedores, roles y ejecución. La instalación típica usa Docker Compose, PostgreSQL, Redis y servicios auxiliares. Las herramientas externas genéricas pueden escribir fuera del control de los turnos y su API de runs no expone un límite de salida equivalente. No se instalaron ni copiaron el frontend o el servidor. Se conserva un conector opcional para su contrato de runs, con herramientas desactivadas, sin delegación de grupo, aprobación manual y cancelación por ID. Requiere permisos de lectura y escritura de ejecuciones e invocación de modelos. Pendiente de prueba contra servidor.

Se evaluó después [OpenAgents Workspace](https://github.com/openagents-org/openagents/tree/920b570cb815b320e3fd4d5133e36696e19052c9/workspace), Apache 2.0. Requiere PostgreSQL, backend Python y cliente Next.js en servicios separados. No se integró. En el entorno del piloto no se encontró Docker ni PostgreSQL accesible y se bloquearon sockets y descargas. Se eligió el cliente nativo Tk 8.6.12 y SQLite 3.45.1 ya disponibles en Python 3.11.9, con LobeHub como integración opcional. Es un cliente de alcance limitado para ejecutar el piloto local sin servidores. El núcleo y su esquema de estado permanecen intactos.
