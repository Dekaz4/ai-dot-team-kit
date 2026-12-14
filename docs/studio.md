# Crear, comprobar y continuar un proyecto

## Primer recorrido

En una sala escribe **«Crea una aplicación local de facturas con clientes y varios conceptos»**. También puedes pulsar **Crear proyecto** sin vincular un repositorio. Si únicamente escribes «quiero crear una aplicación», Dekaz conserva un borrador y pide aclarar el uso. Una instrucción como «añade un campo a #app.py en esta aplicación» mantiene el proyecto actual.

Dot Chat crea una carpeta, inicializa Git, selecciona el equipo y abre una sala Paperclip independiente. La carpeta predeterminada es `Proyectos` junto a la carpeta de datos. Para cambiarla define `DOTCHAT_PROJECTS_DIR` con una ruta local absoluta fuera de cualquier repositorio. La creación no hereda las autorizaciones, mensajes ni memorias de la sala original. Tampoco crea un remoto.

1. Pulsa **Abrir aplicación**. Guarda una factura con dos conceptos de 11,97 € y 0,05 €. Indica dos unidades para el primero y una para el segundo.
2. Comprueba el total de **23,99 €**. Cierra la aplicación desde la sala y vuelve a abrirla. La factura debe mantener los conceptos y el total.
3. La aplicación escucha únicamente en la máquina local. Protege la carpeta del producto. Sus datos están en `facturas.sqlite`, excluido del historial de Git. Respáldalo por separado con la aplicación cerrada. La copia de Dot Chat conserva el chat y su configuración.

## Pedir trabajo en lenguaje natural

Escribe lo que quieres conseguir. Puedes enviar el encargo desde el chat como MASTER o a través de Dekaz. Un mensaje de Dekaz marcado como nota se conserva como nota. Los controles de pausa y cancelación siguen disponibles aunque el modelo no responda.

Con la delegación y el trabajo automático activados, el coordinador puede interpretar una petición libre en una sala disponible. Consulta el objetivo, el estado del trabajo, la versión de Git y los permisos vigentes. La interpretación puede consumir una consulta adicional al modelo configurado. No necesita una frase de activación.

| Si escribes algo como… | Qué puede hacer el equipo |
|---|---|
| «¿Cómo se distingue el margen de los ingresos?» | Responder a la duda en el chat. |
| «Dadme dos formas sencillas de probar esta idea sin modificar nada» | Contrastar alternativas entre especialistas, sin abrir una tarea de código. |
| «Quiero que un autónomo vea cuánto le queda después de descontar materiales. Ocupaos de darle forma» | En un proyecto vacío, proponer un primer flujo, contrastarlo y solicitar a Paperclip una tarea comprobable. |
| «Cuando alguien escribe su nombre con espacios, el saludo queda raro. Dejadlo bien» | En un proyecto existente, revisar la implementación y proponer un cambio acotado sobre la versión inspeccionada. |

El modelo interpreta la petición. El programa comprueba por separado qué operaciones permite la sala. Solo acepta acciones conocidas y deja los archivos, las credenciales y los permisos bajo control local. Un mensaje ambiguo, un rechazo, una decisión importante o una respuesta ilegible no autorizan cambios. En una tarea activa se conserva el responsable y el revisor. Los botones no publican mensajes como si los hubieras escrito tú.

### Destino y autorización

Al crear un proyecto, Dot Chat compara el objetivo completo, el tipo de producto y la plataforma con las salas disponibles. Da prioridad a la actual si es equivalente. Si hay varias candidatas muestra el nombre y la carpeta para elegir. Puedes pedir una copia independiente expresamente. No se combinan historiales ni se borran salas antiguas.

La sala nueva conserva ajustes compatibles del proveedor, el motor, el modelo y el tiempo del turno. En una sala antigua sin configurar se preparan los ajustes al recibir el encargo. Abrir la sala por sí solo no inicia trabajo.

En **Conexiones** puedes activar **Autorizar NVIDIA Build en proyectos nuevos de Dot Chat**. Al crear un proyecto desde cero, Dot Chat guarda un permiso propio de esa sala y repositorio para enviar a NVIDIA Build el objetivo, la instrucción, el código autorizado, los diagnósticos, el historial y la memoria del equipo y de cada agente. Cada sala conserva sus propios datos. Con delegación y motores disponibles, el primer encargo puede empezar directamente.

Esta preferencia personal solo afecta a futuros proyectos creados en Dot Chat. Vincular un repositorio existente, volver a abrir una sala o repetir el mensaje de creación conserva sus permisos previos. Para retirar permisos ya concedidos, entra en **Conexiones** dentro de la sala y cambia el alcance de OpenCode. Desactivar la preferencia global deja de conceder permisos a los proyectos nuevos.

Si un modelo de NVIDIA deja de estar disponible, la selección automática busca un modelo de chat compatible. Si habías fijado un modelo retirado, selecciona **Auto** u otro modelo compatible en el agente afectado y pulsa **Reintentar** en la sala.

### Cuando solo existe documentación

En un proyecto de software creado desde cero, integrar el README deja pendiente la primera versión funcional. Studio conserva el perfil de desarrollo que pide el objetivo y la revisión independiente. Si una sala antigua perdió ese perfil, el equipo puede recuperarlo entre tareas respetando los perfiles fijados y las exclusiones.

Con delegación activa, **Buscar mejoras** y la siguiente ronda automática preparan el primer flujo que se pueda probar. La consulta de solo lectura sigue siendo informativa. Los proyectos cuyo objetivo es escribir documentación conservan su propio flujo.

Para continuar desde una entrega documental, Studio comprueba la rama principal, los cambios locales, la secuencia de entregas, las pruebas y la aprobación del revisor sobre la versión concreta. Puedes usar **Reintentar** en **Primer hito** si la sala quedó bloqueada en una versión anterior. Si hay una pausa, una tarea abierta o una aprobación pendiente, resuélvela antes de continuar.

### Cuando el modelo tarda en responder

Las respuestas de chat de Hermes y NVIDIA directo admiten por defecto hasta cinco minutos de inactividad en la conexión. Los controles de salud y estado conservan sus propios plazos. Si se corta la conexión con Hermes local, Dot Chat comprueba periódicamente su historial hasta diez minutos desde el envío. Guarda una huella por intento para verificar la sala, el agente, la versión y la consulta. Las tareas nativas de Hermes conservan su consulta de estado independiente.

Al volver a abrir la aplicación se puede recuperar una respuesta completada dentro de ese intervalo. Si no hay una coincidencia única y completa, Dot Chat cierra la espera sin reenviar la consulta ni aprobar cambios. Las revisiones canceladas permanecen canceladas.

Cuando haga falta, pulsa **Revisar permiso**. Comprueba el repositorio y el alcance antes de pulsar **Autorizar e iniciar**. La autorización del objetivo, la instrucción y el código se separa de las opciones de historial y memoria. Con los motores disponibles, el equipo retoma la petición pendiente al guardar. Si el primer paso es una consulta, la interpreta antes de decidir si hay trabajo que ejecutar. Las claves y los permisos de otra sala nunca se copian al crear el proyecto.

Producto propone un resultado comprobable y el responsable técnico contrasta la viabilidad. El chat muestra sus intervenciones después de recibir respuestas válidas. Paperclip registra la tarea, OpenCode implementa y otro agente revisa la versión concreta. **Reintentar** conserva el encargo si Paperclip perdió la respuesta del alta. **Cancelar** conserva la rama y el historial. Si Paperclip todavía muestra un encargo cancelado como abierto, la sala pide comprobarlo antes de crear otro.

## Qué entrega cada recorrido

| Encargo de ejemplo | Primera entrega | Qué se comprueba |
|---|---|---|
| «Crea una app para gestionar facturas» | Formulario, listado, clientes, líneas y SQLite | Guardado HTTP, reinicio y recuperación exacta de céntimos |
| «Crea una CLI para inventariar archivos» | Comando Python para listar nombres y tamaños | Carpeta de ejemplo, repetibilidad y error de ruta |
| «Crea una página web para el club» | Página estática con el tema indicado | Interacción en un navegador compatible |
| «Cread un juego de coches» | Pista y controles de conducción | Movimiento y reinicio en Canvas |
| «Crea una aplicación para gestionar préstamos» | Proyecto con objetivo y criterios para el primer hito | El equipo autorizado prepara la primera entrega de Python o web a partir del encargo |

Las primeras cuatro rutas parten de plantillas locales identificadas como tales. Prueban el flujo inicial. Un encargo más amplio conserva su objetivo para el equipo. Si el tipo de producto carece de validador o falta el SDK, la sala conserva el proyecto y explica qué queda por hacer. Generar un README no significa que exista una aplicación terminada. Los destinos móviles y de escritorio requieren herramientas específicas.

La apertura automática de Python está limitada a la aplicación incluida y comprobada. Tras integrar código diferente, la sala detiene la versión anterior y puede mostrar un comando para revisión manual. Revisa los cambios antes de ejecutar código de otra procedencia. Una carpeta temporal y un entorno sin claves no proporcionan aislamiento completo del sistema operativo.

## Activar los tres motores

En una sala Paperclip abre **Conexiones → OpenCode y Hermes en esta sala**. Marca **Usar OpenCode para los turnos de implementación** y **Coordinar y revisar con Hermes**. Elige el modelo de implementación, el tiempo máximo y, si conviene, un modelo distinto por agente. Revisa el proveedor y el repositorio antes de autorizar los datos. Guarda y pulsa **Comprobar** en **Servicios de esta sala**.

La comprobación de salud consulta los servicios y la versión local. La prueba explícita de un modelo utiliza cuota. La autorización del código, los mensajes adicionales y la memoria se gestiona por sala para NVIDIA. Cambiar de modelo dentro de la misma cuenta puede seguir consumiendo la misma cuota. El coste estimado depende del uso que declare el proveedor. Los límites de turnos, tiempo y correcciones evitan bucles.

| Componente | Trabajo que realiza | Evidencia |
|---|---|---|
| Dot Chat | Recibe órdenes de MASTER y Dekaz. Reserva un único trabajo por repositorio y decide el siguiente turno | Identificador de mensaje, tarea y generación de la reserva |
| Paperclip | Conserva las asignaciones y sus cambios. En modo combinado evita lanzar otro trabajador | Incidencia, responsable confirmado y notificaciones pendientes |
| Hermes | Define el alcance y atiende las consultas. Un revisor distinto examina el candidato | Respuesta del turno, modelo, criterios y dictamen sobre la versión |
| OpenCode | Prepara cambios dentro de los archivos autorizados. La ejecución no dispone de shell ni del repositorio Git | Propuesta, sesión compatible, agente, versión y rutas |
| Python y Git | Aplican, prueban, crean el commit y comprueban la integración | Pruebas y versiones de origen, candidato y destino |

Dot Chat inicia los turnos necesarios. Una sala puede tener varios especialistas disponibles y ninguna ejecución activa. La sesión de OpenCode puede reutilizarse cuando coinciden tarea, agente, versión, rutas, modelo y permisos. Las notas privadas siguen vinculadas a la sala y a la identidad del agente. Al cambiar una condición se descarta la continuidad incompatible.

En Windows el modo combinado puede iniciar Hermes con un perfil dedicado bajo la carpeta de servicios. El puerto local habitual de Hermes es 8642 y el de Paperclip es 3100. Si Hermes expone herramientas de ejecución o dos salas requieren proveedores incompatibles en la misma pasarela, corrige el perfil o usa puertos distintos. La configuración de tu Hermes habitual se conserva.

## Qué hacer si se detiene

Cuando una versión se haya cerrado, escribe **«Seguid mejorando esto»** o **«Que decida el equipo»**. Los especialistas contrastarán una propuesta sobre la versión actual. Con delegación activa, un acuerdo sobre un cambio acotado puede crear un encargo. Una pausa manual o una aprobación pendiente siguen requiriendo su propia acción.

El mensaje **«Pues que lo haga»** mantiene la tarea que ya existe. Si todavía no hay una propuesta verificable, el equipo debe reunir evidencias antes de actuar. **«?»** consulta el estado de la sala sin llamar al modelo. Una respuesta marcada **Consulta de solo lectura** no ha creado una asignación. Busca el mensaje de encargo con el nombre del responsable y el revisor.

| Situación | Acción |
|---|---|
| Quieres saber si alguien está trabajando | Escribe **¿Y ahora?**. La respuesta sale del estado local sin consultar un modelo. |
| Se corta la respuesta durante una revisión | Cada participante dispone de un reintento automático por revisión. En NVIDIA el primer turno técnico admite hasta 1.600 o 2.400 tokens según su complejidad. Tras un corte confirmado se reduce el contexto y se permiten hasta 4.096 tokens. Solo se contabiliza el uso comunicado por el proveedor. |
| Aparece **Revisión incompleta** | Si se agota el reintento, pulsa **Buscar mejoras** para iniciar otra revisión. Una respuesta parcial nunca aprueba el cambio. Si el corte fue en una versión antigua al pedir «Mejóralo todo», escribe **Sigue**. Si aún es el último encargo y la versión coincide, se volverá a revisar desde el principio. |
| La revisión detecta un fallo | Se devuelve la evidencia al implementador. Dos rechazos requieren decidir sobre el alcance o cancelar. |
| Quieres interrumpir una operación | **Pausa** detiene nuevas entregas del turno. **Cancelar** conserva la rama y el historial de lo realizado. |
| Cambió la versión tras aprobar | Se revisa la versión nueva. Los cambios importantes esperan una decisión de MASTER vinculada a esa versión. |
| Falta confirmar una entrega tras reiniciar | Consulta el estado y reconcilia con Paperclip y Git antes de repetir. La cola conserva las notificaciones pendientes. |
| Falta evidencia del cierre | La sala indica qué prueba, artefacto o revisión falta. Un simple «Sigue» no autoriza una integración importante. |

Desde MiDot, usa `estado` y `encargar "Crea una app de facturas" --id pedido-001` en la sala vinculada. Reutiliza el identificador de esa orden al recuperar una respuesta perdida. Las notas con `mensaje` permanecen como notas. Para trabajar en un archivo existente indica la ruta con `#`. Mantén abierta la aplicación para que continúe programando los turnos del equipo.

## Actualización, pruebas y vuelta atrás

Al abrir una base anterior con salas, Studio crea y valida un archivo `backups/pre-studio-*.zip` antes de migrar las identidades de memoria. Conserva el esquema SQLite compatible y registra la migración. No compartas ese archivo. Para volver atrás, pausa las tareas, cierra la aplicación, conserva los recibos posteriores y comprueba la copia en una carpeta nueva con la versión anterior antes de recuperar el servicio.

Pruebas reproducibles desde la raíz de la instalación con Python 3.11 o posterior, Git y Node para las pruebas de interfaz.

```powershell
python -B -m unittest discover -s tests -p "test_studio*.py" -v
python -B -m unittest discover -s tests -p "test_turn_lease.py" -v
python -B -m unittest discover -s tests -v
```

En Windows, `python -B -m tests.probe_studio_windows` permite comprobar los ejecutables instalados con inferencia simulada en el propio PC. Consulta la salud de Paperclip en lectura. La prueba con los tres servicios y una cuenta de inferencia real queda separada para que el propietario elija qué datos autoriza y qué cuota consume.
