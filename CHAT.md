# Dot Chat · Guía de trabajo en equipo

Dot Chat abre una ventana de escritorio con una interfaz web local en `127.0.0.1`. En el chat, tus mensajes aparecen a la derecha como **MASTER · Propietario**. Los que llegan por el canal de tu Dot personal también aparecen a la derecha, como **Dekaz · Dot personal**. Los participantes del equipo aparecen a la izquierda. En las salas de Paperclip, **MASTER IA** es el coordinador que puede responder o dar la palabra a un especialista.

## Distribución y tamaños

El selector de la cabecera abre **Proyectos**. El botón de rama muestra la carpeta y la revisión de Git. La rueda dentada abre las conexiones y los modelos. En la sala, pulsa los avatares para ver **Equipo** o los tres puntos para consultar las acciones de la versión.

- **Plan**, **Código**, **Revisión** y **Entrega** abren el objetivo, los archivos, la actividad y la vista previa de la sala de Paperclip.
- En **Cambios**, elige un archivo y alterna entre **Archivo** y **Diferencias**. El panel inferior muestra las pruebas registradas para esa versión. Al abrir un archivo desde un mensaje con versión, usa **Volver a actual** para salir del historial.
- Arrastra la línea azul para cambiar el ancho de la conversación y la línea sobre **Pruebas** para cambiar su altura. También puedes enfocar un separador con Tab y moverlo con las flechas.
- El botón del monitor abre **Apariencia**. La escala inicial es del 90 % y admite del 75 % al 125 %. Puedes ajustar por separado los textos de chat y código y el tamaño de los avatares. **Restablecer** recupera los tamaños iniciales. La aplicación recuerda estos valores entre sesiones.
- En ventanas estrechas, la barra de navegación cambia entre la conversación y el panel seleccionado. El icono de chat vuelve a la sala.

[Plan del rediseño y criterios de aceptación](PLAN-INTERFAZ.md)

## Empezar

1. Con Python 3.11 o posterior y Git, abre **Chat.pyw** o ejecuta `python -B -m dotchat --repo RUTA` desde la carpeta del kit. Indica la raíz de un repositorio local con rama y al menos un commit. Una sola instalación sirve para varios proyectos.
2. En **Proyectos**, elige **Vincular proyecto local** o **Explorar GitHub** y describe el objetivo si lo conoces. Deja marcada la configuración automática del equipo. El alta crea el estado local del kit si falta. Conserva la configuración de un proyecto ya incorporado.
3. En **Conexiones, automatización y consumo**, comprueba los proveedores, modelos y límites. Puedes compartir una conexión o elegir una distinta en **Configurar agente**. La coordinación automática de encargos viene activada por defecto.
4. Escribe **Mejorad este proyecto** para buscar una mejora o una orden concreta como **Actualiza #README.md para mostrar solo Dot Chat y Estandarte** para encargar ese cambio. Con delegación activa, el equipo continúa con la ejecución, revisión y cierre. Deja abierta la aplicación mientras trabajas desde su chat.

| Si quieres… | Usa… | Qué sucede |
| --- | --- | --- |
| Consultar el avance | «Dekaz, ¿cómo va?» o «¿Qué falta?» | Dekaz consulta el estado local sin consumir una intervención ni interrumpir la tarea. |
| Comparar opciones sin editar | «Revisa este repositorio», «@Vega analiza el proyecto» o **+ → Revisar sin hacer cambios** | Se muestra la versión de Git y los hallazgos locales antes del debate, incluso si falta una conexión para responder. |
| Buscar y priorizar | **Buscar mejoras** | El equipo compara hasta cuatro opciones. Con delegación activa, el coordinador puede empezar la primera corrección verificable. |
| Encargar una mejora | «Mejorad este proyecto» | El equipo busca un hallazgo comprobable. Una objeción técnica puede aplazarlo. |
| Encargar un cambio concreto | «Actualiza #README.md para mostrar solo Dot Chat y Estandarte» | Con delegación activa, el objetivo y el archivo versionado crean una tarea. El ejecutor entrega el cambio y el revisor comprueba esa versión. |
| Elegir el alcance personalmente | **Definir manualmente** o **Ajustar propuesta** | Indica archivo, criterios y responsables. **Autorizar e iniciar mejora** habilita ese trabajo. Para delegar los turnos restantes usa **Continuar automáticamente**. |
| Hablar con alguien | `@nombre`, una respuesta directa o `@equipo` | Las menciones dirigen la conversación. Una petición de revisión dirigida puede iniciar una inspección de lectura. |

## Elegir motor y conexión

En **Actividad → Motor de esta sala** se ve qué ruta usa el proyecto.

### Ejecutar una mejora con OpenCode

Desde el chat de MASTER puedes pedir «@equipo, buscad una mejora en este proyecto y haced un commit». El equipo necesita concretar el archivo, el cambio y su prueba antes de abrir la tarea de implementación. Puedes seguir la entrega en la rama de la tarea. Los permisos de integración y publicación en GitHub se gestionan por separado.

En una sala Paperclip, abre **Conexiones → OpenCode y Hermes en esta sala** o **Actividad → Ejecutor OpenCode**. Marca **Usar OpenCode para los turnos de implementación**. Si también marcas **Coordinar y revisar con Hermes**, las consultas y revisiones pasan por Hermes aunque hayas elegido la API directa de NVIDIA en el ajuste global. Puedes activar OpenCode en varios repositorios, en una sola sala por repositorio. Usa perfiles y puertos distintos de Hermes si necesitas combinar salas con OpenAI y NVIDIA.

Elige el modelo de NVIDIA Build por su identificador de catálogo. Puedes usar el predeterminado para varios agentes o asignar otro en **Modelo por agente ejecutor**. En Windows, **Clave de NVIDIA Build** guarda la clave protegida con DPAPI. También puedes iniciar Dot Chat con `NVIDIA_API_KEY` en su entorno. **Comprobar binario local** consulta la versión instalada. **Probar modelo con un ejemplo** envía un archivo ficticio a NVIDIA y puede consumir cuota.

Revisa los permisos antes de activar la sala. El turno incluye el encargo, sus criterios, la versión y los archivos permitidos. Puedes autorizar por separado observaciones adicionales y memoria. OpenCode también incluye metadatos de su entorno en la petición, como la ruta del directorio privado de sesión, que puede contener el nombre de la cuenta del sistema. Elige material adecuado para el endpoint de prueba de NVIDIA.

Al empezar la implementación, Dot Chat abre OpenCode 1.19.x en segundo plano. Le proporciona el contenido de los archivos como datos y recibe el texto propuesto, con las herramientas del agente desactivadas. Python valida y prueba el candidato. Ante un fallo, la sala conserva un diagnóstico breve para el siguiente intento. Un dictamen del revisor aparece después de que exista un commit entregado. Puedes pulsar **Pausar** mientras se ejecuta una prueba local. Desde ese momento, el turno pierde el permiso de publicar. Espera a que termine el trabajador antes de reanudar.

**¿Cómo va?** consulta la tarea registrada en la sala. **Sigue** retoma el encargo pendiente según su fase. Dot Chat guarda la memoria por sala y agente, y asocia la sesión de OpenCode con una tarea, un modelo y unos permisos concretos. Al corregir un cambio, reutiliza la sesión compatible o reconstruye el encargo a partir del estado local. La comprobación de salud y los ensayos con servicios simulados se describen en el [plan del piloto](docs/piloto-opencode.md).

| Motor de la sala | Cómo se prepara | Dónde seguir el encargo |
| --- | --- | --- |
| **DotKit local** | Al vincular un repositorio, es la opción predeterminada si no hay salas Paperclip ni conexión a Hermes y el proveedor predeterminado es distinto de NVIDIA. Configura el proveedor de los participantes para obtener respuestas. | La mejora y sus turnos se registran en la rama `team-state`. |
| **Paperclip + Hermes** | Para cambiar de motor entre tareas, usa **Activar Paperclip + Hermes**. En la sala Paperclip, pulsa **Comprobar** en **Servicios de esta sala** y después **Sincronizar equipo**. Si Paperclip requiere aprobar un alta, aparece **Aprobar alta**. | Paperclip identifica el encargo, Dot Chat conserva su progreso y Git registra las entregas. En **Actividad** puedes consultar el responsable, la fase y la memoria. |

**Modo global del estudio** está en **Conexiones, automatización y consumo**. Sus botones reconfiguran los agentes y las salas de Paperclip de esta instalación. Elige el modo global cuando quieras cambiar todo el estudio.

- **Activar OpenAI Auto en todos los agentes** selecciona el enrutado de OpenAI. En una sala de Paperclip, Dot Chat realiza los turnos de conversación y revisión a través de Hermes Gateway. Comprueba la conexión en **Servicios de esta sala**.
- **Activar NVIDIA Nemotron en todos** aplica la selección de NVIDIA al estudio. Elige **API de NVIDIA** o **Hermes Agent** en la tarjeta de NVIDIA. El modo combinado de OpenCode y Hermes utiliza Hermes para coordinar y revisar.
- **Activar OpenRouter Gratis ($0) en todos** requiere la clave de OpenRouter del alias `DEFAULT` o la variable `OPENROUTER_API_KEY`. Paperclip sigue gestionando los encargos. Dot Chat consulta OpenRouter directamente para obtener las respuestas y puede probar otro modelo `:free` o `openrouter/free` ante saturación. La disponibilidad depende del catálogo y la cuota de la cuenta.

## Trabajar con GitHub

1. **Explorar GitHub**, encima de la lista de proyectos, abre el buscador. El icono de **GitHub** de la barra de navegación abre el proyecto de la sala. Se comprueba la cuenta de [GitHub CLI](https://cli.github.com/) de este PC. Si falta la sesión en Windows, pulsa **Conectar con GitHub**, sigue la ventana de GitHub CLI y pulsa **Comprobar conexión**. En una terminal puedes usar `gh auth login --hostname github.com --web --git-protocol https`. Evita pegar tokens en el chat.
2. Busca entre tus repositorios y los de tus organizaciones, o pega una URL de GitHub o `propietario/repositorio`. **Clonar y abrir sala** crea una copia de la rama predeterminada bajo la carpeta privada de datos y configura el equipo. Si esa copia ya existe se reutiliza tal como está, sin actualizar ni sobrescribir tu trabajo. También puedes vincular una copia existente con **Proyecto local** si tiene un origen `origin` de GitHub.
3. En **Proyecto de esta sala** puedes consultar archivos de texto versionados de la copia local. Pide al equipo que la revise o encárgale una mejora desde el chat. Las operaciones del equipo siguen las preferencias de delegación y de proveedores del proyecto, incluso en repositorios privados.
4. Para compartir la versión integrada, abre **GitHub → Proyecto de esta sala**. Comprueba el repositorio, la cuenta y el commit. **Publicar en una rama nueva** envía ese commit y sus antecesores pendientes si tienes permiso, y comprueba la referencia resultante. La rama principal remota queda intacta. No se suben la base del chat ni la rama independiente de estado. Revisa los datos del historial antes de publicar. Si hay cambios sin confirmar, historial divergente o combinado, o contenido que no se puede comprobar, la publicación queda bloqueada.
5. **Permitir push al equipo**, en ese mismo panel, autoriza a los agentes asignados a implementar en todas las salas de esa copia local. No hace falta configurar a cada agente. Tras el cierre con revisión independiente de la versión exacta, Dot Chat publica su entrega en una rama nueva `dotchat/entrega-<primeros-16-caracteres-del-SHA>` usando la cuenta de GitHub CLI autorizada. La base debe estar ya publicada en GitHub. Los revisores y asesores no reciben ese permiso. El chat informa si el push se confirmó o si la entrega quedó solo en local. Puedes revocar el permiso desde cualquier sala de ese proyecto.
6. **Permitir merge al equipo** habilita el merge de las entregas aprobadas del proyecto mediante pull request, sin permisos individuales. GitHub debe autorizar el merge y la base debe seguir siendo la que se revisó. Si faltan checks o revisiones, el PR queda disponible para usar **Comprobar y hacer merge** en el mismo panel. Después de un merge, sincroniza la rama local con GitHub antes de iniciar otra entrega.

## Coordinar desde tu Dot personal

1. Concede a tu Dot acceso al PC desde la aplicación de escritorio de ChatGPT siguiendo la [guía de OpenAI](https://help.openai.com/en/articles/20001530-getting-started-with-your-dot).
2. En **Actividad** pulsa **Mi Dot de ChatGPT → Activar en esta sala**. Usa **Copiar instrucciones** y **Abrir mi Dot**. Pega las instrucciones en tu conversación con el Dot. La aplicación no envía ese mensaje por ti ni importa tu cuenta o tu memoria.
3. Tu Dot puede leer el estado de la sala, ver el equipo y los últimos doce mensajes abreviados, comentar prioridades, convocar a `@equipo` o a participantes concretos y pedir una inspección. Con la delegación activa también puede buscar una mejora o encargar un cambio concreto e iniciar el flujo habitual con los proveedores configurados. El canal no concede acceso a las acciones de publicación o aprobación manual. Una petición aceptada puede consumir saldo.

**Mantener activo al cerrar** conserva el canal de esa sala. Copia las instrucciones actualizadas una vez. Tu Dot puede usar `MiDot.py estado` y `MiDot.py revisar "tema o archivo"` desde tareas de archivos locales, con la ventana cerrada. La revisión fija una versión de Git y lee los archivos pertinentes en segundo plano. No consume API. Divide la petición por temas o indica la ruta de un archivo para acotar la lectura.

`MiDot.py preguntar "@Agente pregunta"` consulta a un solo especialista con su proveedor y modelo configurado. Prescinde del historial y los relevos. Puede usar la sesión abierta o hacer el turno en segundo plano con la ventana cerrada. `MiDot.py mensaje "conclusión"` deja una nota para la sala, sin llamar a un agente. Usa `debate` solo cuando quieras esa conversación y `buscar` para que el equipo busque una mejora general. Estas dos acciones requieren que Dot Chat esté abierto. Usa `--sala IDENTIFICADOR` si has activado varios canales.

Para encargar un cambio desde tu Dot, usa `python -B MiDot.py --sala ID_SALA --id guia-arranque-01 encargar "#README.md Documenta el comando de arranque"`. En Paperclip, el recibo indica si la tarea se creó, ya existía o quedó en cola. El canal persistente puede registrarla con la ventana cerrada. Consulta `estado` para comprobar su ejecución. Conserva el mismo `--id` si repites el envío. En DotKit, iniciar el encargo requiere delegación activa. Si falta un archivo inequívoco, usa primero `revisar` para concretar el alcance.

El encargo conserva su objetivo y continúa con ejecución, revisión independiente, corrección e integración local cuando el cambio está dentro de la autorización y puede comprobarse. `estado` permite consultar el responsable, la siguiente acción, la versión y el motivo concreto de bloqueo. Una respuesta a `preguntar` solo completa esa consulta; el coordinador sigue siendo responsable del encargo. Los cambios pequeños autorizados no necesitan un nuevo «sigue» ni «integrar en main». Si falta una comprobación suficiente, la tarea muestra qué decisión o evidencia necesita. No se repite automáticamente una llamada de resultado incierto.

El intercambio se valida contra el turno y la revisión del proyecto. Otros procesos del mismo usuario podrían acceder a los archivos del canal. La etiqueta identifica la vía de entrada. **Desconectar** revoca el canal. Los canales temporales también se desactivan al cerrar la aplicación.

## Quién participa

En **Equipo**, junto al nombre de cada agente aparecen su función, actividad y modelo. En reposo se muestra la conexión configurada (por ejemplo, **OpenAI · Auto**); durante el turno aparece el modelo elegido en cuanto el motor lo comunica. Los mensajes conservan el modelo registrado al responder. El filtro distingue **Todos**, **En tarea** y **Ahora**: tener una tarea asignada no significa que haya una llamada en curso. Despliega la ficha para consultar la responsabilidad o configurar el agente.

Pulsa la rama de la cabecera para consultar la carpeta, la rama de destino y el commit revisado. Si la aplicación se abrió desde otra carpeta, **Abrir sala de Dot Chat** permite vincularla como proyecto con su propio historial. La cabecera enlaza al repositorio si el `origin` identifica un proyecto de GitHub, incluso sin iniciar sesión. Si no hay uno reconocido, muestra **Proyecto local**. En ventanas estrechas, usa **⋯ → Repositorio y versión**.

El alta cruza el objetivo con las señales del repositorio, sus módulos, manifiestos, documentación y pruebas. El análisis por módulos lee como máximo 4.096 archivos y 16 MiB en conjunto. El equipo dispone de un catálogo ampliable de 100 especialidades. Si la inspección es parcial, comprueba qué faltó antes de dar por cubierta un área.

Entre tareas, **Analizar equipo → Autoconfigurar equipo** revisa también las fichas existentes. Corrige roles genéricos de plantillas conocidas, completa las instrucciones, la identidad visual y las conexiones que falten, y conserva los modelos fijos y la personalización manual. Los ajustes se limitan a la sala activa. El resumen indica cuántas fichas se actualizaron y cuántas se crearon.

En una tarea automática, el ejecutor o la persona revisora pueden pedir una **consulta especializada** con una pregunta, un motivo y una entrega. El coordinador busca cobertura o prepara una identidad de apoyo. El asesor recibe la pregunta técnica, sus instrucciones y referencias mínimas de contexto, sin adjuntar el archivo ni el historial. Interviene por turno, sin capacidad de escribir, votar o delegar. El solicitante recupera el trabajo con el diagnóstico. La consulta consume presupuesto. Si se justifica una incorporación permanente, se intenta al terminar la tarea, con los límites vigentes.

En salas de **Paperclip + Hermes**, MASTER IA también puede convocar apoyo durante **Buscar mejoras** o un debate. Por ejemplo, solicita Producto cuando solo hay documentación inicial y el objetivo aún no está definido, o Marketing si se pide posicionamiento o lanzamiento. Reutiliza perfiles que ya cubren la competencia y configura los demás como especialistas **Bajo demanda**. Puede abrir hasta dos consultas de apoyo en una ronda. El resultado se pasa al siguiente agente, se guarda como asesoría de esa sala y el especialista reutiliza las observaciones del revisor cuando vuelve a intervenir. Si solo hay un README y falta el código que se menciona, MASTER IA puede acotar la tarea al README. **Buscar mejoras** inicia esa tarea con la delegación activa; una propuesta pendiente aparece en **Detalles → Mejora de código** y caduca si cambia el commit. En **Actividad → Ver debate técnico** puedes leer el intercambio interno.

En una sala de Paperclip, **MASTER IA** puede responder a un mensaje sin destinatario explícito. El modelo depende del modo global y de la ruta elegida. Para recibir la respuesta de otro integrante, usa `@nombre`; `@equipo` abre el debate. Si pides **ideas para una aplicación**, Producto y Marketing aportan sus perspectivas y MASTER IA te presenta las opciones. **«Elige la idea 2»** guarda tu elección; **«Crea el prototipo de la idea 2»** encarga un `prototype.html` independiente, con ejecución y revisión separadas. En **Detalles → Actividad** puedes seleccionar a MASTER IA como agente principal de tu cuenta en Paperclip sin cambiar el rol de QA de Brais.

En una propuesta de ideas, **Consultas del equipo** muestra los aportes de Producto y Marketing debajo de la respuesta de MASTER IA. Si preguntas «¿Qué quieres que te diga?», recupera la decisión pendiente. Las preferencias explícitas se guardan en esa sala para las siguientes respuestas.

Cada sala de Paperclip prepara **perfiles en reserva** según su objetivo y las especialidades del repositorio. En **Equipo**, despliega una ficha para ver su responsabilidad, entrega esperada y memoria privada. **Consultar** prepara una mención del perfil para que MASTER IA lo convoque. La memoria compartida recoge decisiones de la sala. Cada perfil conserva además sus propias notas dentro de esa sala. Al preparar su contexto, Dot Chat combina esas decisiones con las notas del participante convocado. En un proyecto con solo documentación, la primera entrega de README puede abrir una sola ronda de descubrimiento con Producto e Ingeniería si la delegación está activa. **Siguiente paso** muestra si toca explorar ideas, elegir una o preparar el prototipo.

Con **Delegar las decisiones** activado, **«Elige tú»** o **Buscar mejoras** en una sala inicial con ideas pendientes permite a MASTER IA contrastar la viabilidad, guardar la elección y encargar un prototipo local sin volver a preguntar. Puede consultar una especialidad antes de contestarte; verás el aporte en **Consultas del equipo**. La implementación y la revisión siguen separadas. Los cambios importantes requieren tu decisión en **Mejora de código**.

## Del mensaje a la integración

En **Paperclip**, un encargo vincula el objetivo, los criterios de aceptación y los archivos permitidos al commit de partida. La ruta de ejecución admite un máximo de cinco archivos acordados por turno. El ejecutor propone el parche y Dot Chat lo aplica y comprueba en la rama `paperclip/<id-de-tarea>`. La revisión corresponde a otro agente y se vincula al commit entregado. En la conversación, **Ver evidencia** permite consultar el archivo, la versión, la prueba o el dictamen cuando el evento los incluye. Para una decisión importante, abre **Tu decisión** o **Detalles** y usa **Aprobar cambio grande (MASTER)** en la tarjeta de la tarea. Una revisión técnica, una aprobación del propietario y una integración son pasos distintos.

En **DotKit local**, el flujo del chat es el siguiente.

1. **Inspección y conversación.** Un encargo concreto fija el objetivo y un archivo versionado antes de iniciar la ejecución; no necesita una búsqueda general ni un debate previo. La búsqueda de mejoras examina hasta 256 archivos aptos de hasta 64.000 bytes de una revisión de Git. También inspecciona documentación en repositorios sin código. Cuando solo hay una muestra sin hallazgos, muestra el resultado local y termina sin llamadas. Cuando hay indicios, el equipo contrasta las opciones, riesgos y comprobaciones. La consulta comparte un resumen de evidencias sin adjuntar el código inspeccionado.
2. **Delegación.** En **Conexiones, automatización y consumo**, activa la coordinación y **Delegar las decisiones en Dekaz** para todos los proyectos vinculados a esos datos locales. Esto permite compartir el archivo de la tarea y sus cambios con las conexiones configuradas sin confirmar cada archivo, con posible consumo de saldo. El parámetro `--delegate` habilita esta preferencia si aún no has elegido una política. Desmarcarla y guardar prevalece en los siguientes arranques. Sin delegación se conserva el permiso por tarea para conexiones externas. Una consulta inicial ya puede consumir llamadas.
3. **Cambio aislado.** Se admite un archivo de texto ordinario ya versionado de hasta 96.000 bytes por tarea. Se excluyen rutas sensibles, ocultas y extensiones incompatibles. La aplicación valida el cambio y crea una rama `chat/<id-de-tarea>` con un índice temporal. No aplica el parche sobre tus archivos de trabajo. Si el hallazgo tiene una regla comprobable, se contrasta la edición con el punto original.
4. **Revisión independiente.** Otro participante recibe la versión exacta y el cambio. Un rechazo devuelve el motivo al equipo para corregirlo. El chat se detiene tras dos rechazos de la misma tarea. Las pruebas y decisiones se identifican por los eventos correspondientes. Puedes ver los detalles técnicos con el botón de registro.
5. **Integración.** Con delegación, Dekaz contrasta el cambio real con el objetivo, el hallazgo cuando lo haya y la versión aprobada. Puede integrar un cambio documental pequeño solicitado, una espera acotada y comprobada, incluidas pruebas de regresión aisladas añadidas en la misma clase, una corrección de documentación interna o una inicialización aislada de estado mutable en una función privada. Reevalúa una entrega automática pendiente al activar la delegación o actualizar la política, sin repetir las llamadas. Los cambios grandes, sensibles o de efecto incierto quedan en **Mejora revisada** con el motivo. Solo se admite un avance rápido local en la rama de destino activa, con el directorio limpio y las versiones previstas. El kit comprueba la ascendencia y el contenido integrado antes de cerrar. El push del equipo se autoriza aparte, por proyecto, en el panel de GitHub.

Las comprobaciones de Python, JSON y texto son estáticas. Para un hallazgo de espera de procesos hay además un ensayo aislado con procesos de prueba controlados. Ese ensayo no ejecuta el código del proyecto. Si necesitas pruebas funcionales, ejecútalas sobre la versión revisada en un entorno autorizado antes de integrar. La aprobación de un agente no demuestra que se haya ejecutado la batería de pruebas del proyecto.

## Fallos, consumo y recuperación

### Identificar la instalación y la sala

En Windows, abre las propiedades de **Abrir-Dot-Chat.lnk**. El archivo `Chat.pyw` de **Destino** identifica el código que ejecutas. El argumento `--data` identifica la carpeta con la base privada `chat.sqlite` y `--repo` indica el proyecto inicial. Una sala puede analizar un repositorio diferente de la carpeta que contiene la aplicación. Para identificar la versión del código, ejecuta `git rev-parse HEAD` y `git status --short` en la carpeta de `Chat.pyw`.

### Recuperar un turno de Paperclip

| Lo que muestra la sala | Qué ocurre |
| --- | --- |
| Esperando servicio | Studio comprueba si la API necesaria está disponible. Conserva una incidencia y actualiza su estado al recuperar el servicio. |
| Configuración de proveedor pendiente | Un turno en curso conserva el proveedor que aceptó el trabajo. La nueva configuración se aplica al siguiente turno. En OpenRouter Free, Dot Chat consulta el modelo directamente y Paperclip registra el trabajo. |
| Envío incierto | La reconciliación busca el identificador original. Los turnos nuevos guardan ambas URLs. Si cambia un destino, restáuralo para consultar el turno anterior. Los turnos históricos pueden carecer de esa información. Dos respuestas de identificador desconocido mantienen la incertidumbre. |
| Revisión en espera | **Buscar mejoras** conserva la petición, el commit y las intervenciones del equipo. Si OpenRouter limita las llamadas, **Sigue** se refiere a esa revisión. Dot Chat la retoma al vencer la espera o al volver a abrir la aplicación. |
| Respuesta truncada | **Buscar mejoras** reintenta una vez con un fragmento acotado y pide archivo, línea, cambio y prueba. El revisor recibe la propuesta sobre el mismo commit. En creaciones HTML por etapas se conserva el último SHA completo para poder seguir con un documento mínimo y parches. |
| Cambio grande pendiente de MASTER | El revisor emite su dictamen sobre un SHA concreto. MASTER decide sobre esa versión. Una modificación posterior requiere otra revisión. |

La integración local actualiza la rama de destino del repositorio de la sala. El panel de GitHub distingue esa operación de la publicación de la rama y de la incorporación de la entrega en la rama remota de destino. Si GitHub está inaccesible, la confirmación remota sigue pendiente.

El selector **OpenRouter Gratis ($0)** de Studio usa la conexión OpenRouter `DEFAULT` o su variable `OPENROUTER_API_KEY`. La prueba de conexión comprueba por separado la clave y el catálogo, sin pedir una respuesta al modelo. Al sincronizar la sala o preparar el siguiente turno se actualizan las fichas antiguas. Los alias por agente y los proveedores alternativos del modo genérico **Gratis** pertenecen a la configuración de conexiones.

Para usar **NVIDIA Nemotron**, abre **Conexiones** y elige el transporte en la tarjeta NVIDIA. **API de NVIDIA** usa la clave de esa tarjeta o `NVIDIA_API_KEY` y conecta con `https://integrate.api.nvidia.com/v1`. **Hermes Agent** pide el proveedor NVIDIA al gateway de la sala en cada turno. Si Dot Chat inicia Hermes localmente, puedes guardar la clave en **Configurar clave de la API de NVIDIA**. Hermes la carga al arrancar. Si usas un gateway externo, configura la clave en ese gateway. El botón **Probar** consulta el catálogo o la configuración de Hermes sin generar texto.

Hermes conserva las alternativas de proveedor configuradas en su propio perfil. Para limitar también los fallos de servicio a NVIDIA, desactiva esas alternativas en Hermes o selecciona **API de NVIDIA**.

En automático, Dot Chat consulta el catálogo de la conexión elegida. Prefiere Nano para mensajes breves y Ultra (`nvidia/nemotron-3-ultra-550b-a55b`) para coordinación, trabajo técnico y revisión. Si falta el modelo preferido, elige otro modelo de chat compatible del catálogo. La versión `nvidia/nemotron-3-super-120b-a12b` está retirada de la selección. Si habías fijado ese modelo en una ficha, elige **Auto** u otro modelo compatible. Los turnos ya enviados conservan su conexión para la recuperación.

Antes de una migración, comprueba la copia en un directorio nuevo. Desde la carpeta de la aplicación puedes ejecutar lo siguiente en Python, sustituyendo las dos rutas por las tuyas. Los recuentos se contrastan con el manifiesto y SQLite comprueba la integridad. Las credenciales protegidas por Windows dependen de la cuenta que creó la copia.

```python
from pathlib import Path
from dotchat.backup import create_backup, restore_backup

respaldo = create_backup(Path("ruta/a/datos"))
resultado = restore_backup(respaldo["archive"], Path("ruta/nueva/ensayo"))
print(resultado["integrity"], resultado["counts"])
```

La integración continua de Windows usa repositorios temporales, Git real y proveedores simulados. La prueba de Studio abre la aplicación mediante un acceso directo de ensayo y comprueba la vista previa en Chrome. Para repetir el caso del juego desde la revisión histórica, define `DOTCHAT_RACING_BASE_REPO` con un repositorio que contenga `733e28eb36` y ejecuta `python -B -m unittest tests.test_racing_acceptance`. La prueba escribe las referencias en su propio repositorio temporal.

En Windows, Dot Chat puede iniciar servicios **ya instalados y configurados** en segundo plano. Los puertos locales predeterminados son `3100` para Paperclip y `8642` para Hermes Gateway. Si una sala muestra un error de conexión, consulta **Detalles → Actividad → Salud** para identificar el servicio afectado. Comprueba el endpoint configurado y su registro antes de volver a enviar el encargo. Paperclip conserva su instancia y base de datos. Para arrancarlos con la ventana de Dot Chat cerrada, usa `pythonw.exe -B Chat.pyw --services-only` con el mismo `--data` de tu acceso directo. Los registros de arranque quedan en `services/paperclip.log` y `services/hermes.log` dentro de esa carpeta de datos.

En una tarea de **Paperclip**, **Pausar** revoca el identificador de la ejecución y solicita su cancelación al servicio. Si pierdes la conexión, **Reconciliar** consulta el resultado pendiente. Usa **Reanudar** para recuperar la fase registrada y **Cancelar** para archivar la tarea conservando la rama y los dictámenes. Antes de repetir una operación con resultado incierto, consulta primero su estado.

En una sala con **DotKit local**, utiliza los controles siguientes.

| Aviso o situación | Qué hacer |
| --- | --- |
| Respuesta incompleta o inválida | El fallo carece de entrega aceptable. En modo automático, el límite explícito de salida o un formato inválido permiten un reintento breve si queda margen. Si aparece **Reintentar este turno**, conserva el encargo y las observaciones anteriores. |
| Conexión interrumpida, cuota o resultado desconocido | Comprueba la cuenta y si terminó la operación antes de repetirla. **Descartar intento** registra un fallo técnico y libera el turno vigente. Conserva la tarea y sus revisiones. |
| Límite de intervenciones, tiempo o salida de la ronda | Resuelve primero el trabajo pendiente. Entre turnos, **Nuevo debate** renueva la ronda y retira el borrador pendiente. Conserva el historial, el gasto acumulado y los límites de la tarea. **Ajustar** cambia los topes entre tareas. |
| Operación del kit sin confirmar | Usa **Recuperar operación** para repetir la misma solicitud con su clave original. Comprueba el estado antes de crear otro intento. |
| Trabajo detenido | **Pausar** vacía la cola y detiene el proceso local. Si la ejecución externa es incierta, comprueba su parada antes de **Reanudar**. La recuperación no reenvía automáticamente la llamada. |
| Cancelar una mejora en pausa | Pulsa **Cancelar mejora**, indica el motivo y confirma con **Cancelar y archivar**. Se conservan la rama, el historial y los dictámenes. El proyecto queda libre para otro encargo distinto. Tras dos rechazos, esta es la salida de la tarea. |

En DotKit local, las salas nuevas empiezan con 24 intervenciones, 15 minutos y hasta 1.800 tokens de salida por intervención, con una reserva total de 43.200 por ronda. Las existentes conservan sus ajustes. Durante una mejora puedes ampliar las intervenciones y la reserva total cuando termine la llamada en curso. El límite de ejecuciones de la tarea se mantiene.

**Consumo** muestra el gasto estimado acumulado de las respuestas registradas. El proveedor aplica los cargos y sus propias cuotas. Una llamada fallida también puede consumir recursos. Los puntos de planificación sirven para asignar perfiles. En DotKit, el modo **Gratis** puede usar OpenRouter u Ollama. Para que las consultas de los perfiles se procesen en tu equipo, configura explícitamente en cada uno un modelo de Ollama con endpoint local. En una sala Paperclip, comprueba el cliente efectivo del estudio y el destino del modelo que usa Hermes antes de compartir contenido.

## Privacidad y conexiones

- El historial, las propuestas y la configuración se guardan en `~/.dotchat` o en la carpeta elegida con `--data RUTA_PRIVADA`. Usa una sola sesión por directorio y mantenlo privado, fuera de los repositorios. En Windows, DPAPI protege las claves almacenadas bajo la cuenta del usuario. En otros sistemas, el almacén usa Base64, una codificación reversible. Allí conviene inyectar las claves por variables de entorno y restringir el acceso al directorio de datos. No compartas la base SQLite ni la URL temporal de la sesión.
- Puedes inyectar claves mediante variables de entorno como `OPENAI_API_KEY` u `OPENROUTER_EQUIPO_API_KEY` para el alias `EQUIPO`. Reinicia después de cambiar el entorno. No pegues claves en el chat. Revisa la dirección de cualquier conexión personalizada.
- En conversación normal, el proveedor recibe contexto reciente de la sala. Una referencia explícita `#ruta/archivo.py` puede adjuntar hasta tres archivos del mensaje, con hasta 14.000 caracteres por archivo. Revisa tú también el contenido sensible. Las menciones y los adjuntos por sí solos no otorgan un turno de escritura; una orden concreta sobre el archivo puede crear un encargo dentro de la delegación activa.
- El modo `bridge` requiere un operador. Entrega el archivo privado `RUN.request` al agente designado. Escribe de forma atómica `RUN.response` en UTF-8 con una línea JSON que contenga el mismo `run`, un `request` único y `text` con la respuesta solicitada. No compartas el secreto del turno.
- Dot Chat usa estado local. Si el proyecto comparte `team-state` entre clones mediante un remoto, sigue la [guía del motor](README.md) con el mismo remoto autorizado.

## Comprobar el flujo sin usar una API real

Desde la carpeta del kit, ejecuta las pruebas en repositorios temporales con respuestas controladas.

```sh
python -B -m unittest discover -s tests -p "test_automation.py" -v
python -B -m unittest discover -s tests -v
```

El primer comando recorre el encargo, la revisión, el rechazo, la corrección, la integración confirmada y las consultas de apoyo. El segundo añade las pruebas de selección, límites, recuperación y presentación. Estos ensayos no certifican la disponibilidad de una cuenta ni la respuesta de un servicio externo.
