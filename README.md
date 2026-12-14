# AI Dot Team Kit · Dot Chat

**Dot Chat Studio** permite iniciar un proyecto desde una conversación o desde MiDot. La guía [Crear, comprobar y continuar un proyecto](docs/studio.md) explica la primera entrega local, la activación de Paperclip, Hermes y OpenCode por sala, y cómo recuperar una revisión interrumpida.

Chat de escritorio para coordinar agentes de desarrollo y revisar cambios en Git. Los perfiles se eligen por proyecto y por tarea. Cada entrega se vincula a un commit y necesita una revisión independiente antes del cierre.

**Piloto local para un usuario.** La aplicación y la CLI utilizan Python 3.11 o posterior, Git y la biblioteca estándar (incluidos SQLite y Tk para los avisos de escritorio). La conexión con modelos, Paperclip y GitHub se configura aparte.

[Guía de Dot Chat](CHAT.md) · [Ejemplo de conversación](examples/conversacion.html) · [Guía para el coordinador](DEKAZ.md)

[Plan de desarrollo y criterios de aceptación del piloto OpenCode](docs/piloto-opencode.md)

Las pruebas del flujo completo usan proveedores simulados. Consulta la guía para configurar las conexiones de tu equipo.

## Inicio rápido

```sh
git clone https://github.com/Dekaz4/ai-dot-team-kit.git
cd ai-dot-team-kit
python -B -m dotchat
```

En Windows también puedes abrir **Chat.pyw**. En la sala, vincula un repositorio local con al menos un commit y elige **Revisar sin hacer cambios** para tu primera consulta. Para probar el ciclo de Git sin credenciales ni modelos, ejecuta `python -B demo.py` desde la carpeta del kit. La demo crea y elimina su propio repositorio.

## Qué componente hace cada cosa

| Componente | Dónde se usa | Qué controla |
|---|---|---|
| Dot Chat | Ventana local en `127.0.0.1` | Mensajes, participantes, conexiones y memoria por sala y agente. Guarda los datos en `~/.dotchat` por defecto. |
| Paperclip | Salas con el motor `paperclip` | Coordina las tareas y sus asignaciones. Dot Chat registra la ejecución en la sala, valida el cambio en Git y vincula la revisión a la versión entregada. |
| Proveedores de modelos | Conversación y revisión en salas Paperclip | OpenAI usa Hermes Gateway. NVIDIA Nemotron permite elegir la API directa o Hermes Agent. OpenRouter Gratis consulta OpenRouter directamente. |
| OpenCode 1.19.x | Implementación opcional en salas Paperclip | Prepara cambios con NVIDIA Build sobre los archivos autorizados. En el modo combinado, Hermes coordina y revisa. Dot Chat prueba el cambio antes de crear el commit. |
| Dot Kit | Alta de proyectos, CLI portátil y salas con el motor `dotkit` | Mantiene la configuración del equipo en la rama `team-state`. En el flujo Dot Kit también registra allí los turnos, las evidencias y el cierre. |

El motor y el proveedor son dos ajustes distintos. Los proyectos creados desde cero en Studio usan Paperclip. Al vincular un repositorio sin elegir motor, Dot Chat prefiere Paperclip si NVIDIA es el proveedor predeterminado, si otra sala ya usa Paperclip o si hay una credencial o URL de Hermes configurada. En los demás casos elige Dot Kit.

En **Conexiones** puedes aplicar OpenAI, OpenRouter Gratis o NVIDIA Nemotron a todo el estudio. Para configurar el ejecutor en una sala Paperclip, abre **OpenCode y Hermes en esta sala** y revisa los permisos de envío. Consulta la [guía de conexiones](docs/studio.md) y la selección de [motor](dotchat/store.py) y [cliente](dotchat/paperclip_engine.py).

Si Paperclip o Hermes no responde, comprueba la URL del servicio que utiliza la sala. Los puertos locales predeterminados son `3100` para Paperclip y `8642` para Hermes. El arranque auxiliar utiliza instalaciones ya configuradas. Consulta los pasos de [conexión y recuperación](CHAT.md#fallos-consumo-y-recuperación).

## Chat de escritorio

La conversación y el visor de cambios comparten la pantalla. Puedes ajustar el ancho de los paneles, la escala, las letras y los avatares en el [espacio de trabajo de Dot Chat](CHAT.md#distribución-y-tamaños).

Abre **Chat.pyw** o ejecuta `python -B -m dotchat --repo RUTA` desde la carpeta del kit. Elige la raíz de un repositorio local con al menos un commit. La interfaz web local abre una ventana de escritorio y conserva los datos fuera del proyecto. Al vincularlo, indica el objetivo si lo conoces y deja activada la configuración automática del equipo. En una sala existente, usa **Analizar equipo** entre tareas.

- **«Revisa este repositorio»** inicia una inspección de lectura, también al mencionar a un agente. **Buscar mejoras** compara hasta cuatro opciones y agrupa indicios similares en una sola conversación.
- **GitHub** usa tu cuenta de GitHub CLI para buscar y clonar repositorios, leer archivos y publicar cambios en una rama nueva. [Configurar GitHub](CHAT.md#trabajar-con-github).
- **Mi Dot de ChatGPT** abre un canal local para que tu Dot con acceso a este PC pueda consultar la sala, dirigir debates y pedir mejoras. [Conectar tu Dot](CHAT.md#coordinar-desde-tu-dot-personal).
- **Analizar equipo y ajustar agentes** adapta las fichas a las especialidades detectadas y respeta los ajustes manuales de cada sala.
- **Delegar las decisiones en Dekaz** permite que el equipo comparta archivos con sus proveedores y que el coordinador integre localmente correcciones acotadas tras una comprobación y revisión independiente. La opción se aplica a todos los proyectos vinculados. Con ella activa, **Buscar mejoras** puede iniciar una tarea. Para consultar sin editar, usa **Revisar sin hacer cambios**.
- **«Mejorad este proyecto»** encarga una mejora. Con la coordinación automática activada, el equipo trabaja por turnos en una rama aislada tras obtener los permisos necesarios. Si hace falta, pide una consulta especializada de solo lectura. La misma persona revisora comprueba las correcciones de cada versión.
- **Mejora revisada** muestra el motivo cuando el coordinador necesita una decisión sobre una entrega. La delegación permite integrar automáticamente cambios comprobados de bajo impacto. Publicar en GitHub es una operación aparte.

Las consultas pueden consumir llamadas aunque todavía no hayas autorizado compartir el archivo. Consulta la [guía de conexiones, permisos, pruebas y recuperación](CHAT.md). La aplicación local no se sincroniza con una cuenta de Dots personales.

Una instalación sirve para varios repositorios Git. La rama `team-state` contiene las vistas del equipo. En una sala Paperclip, consulta la tarea en Dot Chat y su incidencia en Paperclip. Para el piloto de la CLI Dot Kit, los siguientes apartados explican cómo consultar la única mejora activa y reclamar un turno por proyecto, incluidas las asesorías.

## Empezar con Dekaz

Facilita a Dekaz este paquete y el repositorio de trabajo. El archivo `DEKAZ.md` contiene las instrucciones reutilizables para interpretar la petición y preparar cada alta. Puedes darle esta indicación una vez en el contexto en que vaya a trabajar.

> Usa las instrucciones de DEKAZ.md del paquete ai-dot-team-kit.zip para coordinar mis proyectos. Cuando te diga «analiza este proyecto, elige el equipo adecuado y prepara la primera mejora», inspecciona el repositorio, explica el equipo mínimo y las entregas, prepara una sola mejora y utiliza el kit para los turnos.

El asistente realiza el análisis de necesidades. El programa inspecciona archivos y versiones, selecciona perfiles a partir de ese análisis y controla los turnos. El ZIP por sí solo no modifica la configuración de una cuenta ni inicia procesos, agentes o tareas programadas.

## Probar sin modificar proyectos existentes

Se necesitan Python 3.11 o posterior y Git. No hay paquetes adicionales. Desde la carpeta descomprimida, ejecuta en PowerShell, macOS o Linux los siguientes comandos. Si procede, sustituye `python` por `py -3` o `python3`.

```sh
python demo.py
python -B -m unittest discover -s tests -v
```

La demostración crea un repositorio temporal, prepara una mejora del importador de pedidos, aplica un cambio, comprueba tres casos en otro proceso, integra el commit, verifica el cierre y elimina el entorno temporal. Las identidades son simuladas en la demostración. Puedes consultar las vistas de ejemplo en [TEAM.md](examples/TEAM.md) y [BOARD.md](examples/BOARD.md).

## Motor común

Usa `python dotkit.pyz` desde la carpeta del kit o indica la ruta absoluta al archivo. Para trabajar directamente con el código fuente, sustituye `dotkit.pyz` por `dot.py`. Para regenerar el paquete de la CLI con cambios en `dotkit/`, ejecuta `python build.py`. La interfaz y los clientes remotos se cargan desde `dotchat/`.

```powershell
$kit = 'C:\Herramientas\ai-dot-team-kit\dotkit.pyz'
$repo = 'C:\Proyectos\MiProyecto'
python $kit doctor --repo $repo
python $kit inspect --repo $repo --target main
python $kit catalog
python $kit propose --repo $repo --input alta.json
python $kit adopt --repo $repo --input alta.json
python $kit status --repo $repo
python $kit validate --repo $repo
git -C $repo show team-state:.team/TEAM.md
```

La secuencia anterior usa el estado local de un solo repositorio. Para trabajar desde distintos clones, elige desde el alta un remoto autorizado y añade `--remote origin` a cada comando de proyecto. Usa el mismo nombre en todos los clones. En ese modo, las escrituras publican la rama `team-state` en el remoto seleccionado. Antes de usarlas, comprueba permisos y visibilidad. En un repositorio público los datos de la rama también son públicos. Evita información privada en las evidencias. No mezcles el modo local con el compartido.

La inspección se apoya en un commit confirmado y muestra por separado el estado del directorio de trabajo. Lee una muestra acotada del código y la documentación. Si `truncated` es verdadero, completa la inspección en los archivos relevantes. Las herramientas identificadas por manifiestos son indicios. El coordinador debe confirmar su disponibilidad. El motor no descarga dependencias ni ejecuta el código inspeccionado.

## Panel de actividad

Genera una instantánea HTML local y ábrela en tu navegador habitual. Puedes repetir `--repo` para incluir varios proyectos y elegirlos desde la lista. El buscador admite nombres, tareas y perfiles. Despliega los criterios para consultar el alcance de la mejora.

```powershell
python $kit dashboard --repo $repo --output panel.html
python $kit dashboard --repo $repo --repo 'C:\Proyectos\OtroProyecto' --output equipos.html
```

El panel separa los perfiles disponibles de quienes participan en la tarea y los turnos vigentes cuando se generó el archivo. Muestra los diez últimos turnos de la tarea activa o de la última mejora integrada, con horas UTC. Un turno vigente indica una reclamación registrada. El panel no comprueba si el proceso sigue vivo.

Si solo algunos proyectos tienen un estado local legible y válido, se genera una vista parcial con los proyectos disponibles y un aviso con el número de omitidos, sin mostrar rutas privadas. La salida JSON indica `projects` y `omitted`. Si ninguno es utilizable, el comando devuelve un error y conserva el HTML anterior.

Para actualizarlo, repite el comando y vuelve a abrir el HTML. El archivo de salida se reemplaza. Guárdalo fuera de los repositorios y revisa los nombres, identificadores y criterios antes de compartirlo. La exportación funciona sin red y deja intacta la rama de estado. Con `--remote origin` lee exclusivamente la copia local de `origin/team-state`, que puede estar desactualizada. Sincroniza esa referencia antes de exportar si necesitas datos más recientes.

## Incorporación y selección

[alta.json](examples/alta.json) es una solicitud de ejemplo. Dekaz sustituye el proyecto, el SHA de `inspect`, el objetivo, las evidencias, las restricciones, las herramientas comprobadas, el riesgo y la complejidad. El comando `propose` permite examinar la composición sin crear la rama de estado. `adopt` guarda el proyecto y, si se incluye `task`, prepara la primera mejora en la misma operación.

| Campo | Cómo se utiliza |
|---|---|
| `needs` y `task_needs` | Competencias justificadas para el proyecto y subconjunto de la primera tarea. |
| `work` | Motivo y entrega concreta por competencia. |
| `prefer`, `require`, `exclude` | Desempates, requisitos y exclusiones de perfiles. Una incompatibilidad se informa. |
| `verify_needs` | Competencias adicionales obligatorias para el verificador. |
| `catalog` | Fichas nuevas o adaptadas con nombre, motivo, responsabilidad, entrega, activación, fases, herramientas, competencias y coste. Usa la salida de `catalog` como modelo. |
| `budget` | Tope de coste relativo del equipo disponible. Son unidades de planificación, sin conversión a euros ni tokens. |
| `limits` | Una mejora y un turno. Por defecto se permiten 3 intentos por turno, 3 ciclos, 24 ejecuciones totales y 45 minutos por turno. |
| `task` | Identificador único, título, criterios comprobables y competencias de la mejora. |

El selector intenta cubrir las competencias y la verificación independiente con el menor equipo viable del catálogo disponible. A continuación minimiza la participación activa y considera las preferencias, la especialización de la revisión y el coste. El resultado depende de los requisitos declarados y se puede revisar. Una competencia disponible puede quedar en reserva durante varias mejoras.

## Turnos y comandos

Todas las escrituras aceptan `--input archivo.json` o `--input -` para leer JSON por entrada estándar. Usa una clave `op` única por operación y conserva el mismo contenido en los reintentos. Si se repite una operación completada, devuelve el estado actual con `duplicate=true`. Reutilizar su clave con otros datos da error. Los códigos de salida son 0 para éxito, 2 para solicitud o comprobación fallida y 3 para conflicto de escritura. Tras un conflicto, vuelve a consultar el estado.

| Comando | Efecto |
|---|---|
| `status` | Separa `available`, `required` y `running`. Muestra responsable, fase, versión, consumo, pausa y último dictamen. |
| `start` | Recibe `op` y `task`. Elige participantes dentro del equipo ya disponible. |
| `step` | Reclama un turno, entrega el resultado o registra un fallo técnico. También admite consultas de solo lectura. |
| `changes` | Recibe `op`, `task`, `sha` y `reason` para pedir ajustes a la versión aprobada antes de integrar. Requiere margen para corregir, revisar y cerrar. Mantiene el revisor. |
| `withdraw` | Recibe `op`, `task`, `sha`, `reason` y `stopped=true`. Archiva una tarea en pausa, incluso tras dos rechazos. Exige que todos sus turnos hayan terminado, que el SHA coincida con la última versión de la tarea y que el destino siga en el commit de partida. Conserva las entregas y los dictámenes. |
| `pause` | Recibe `op` y `reason`. Invalida cualquier turno en curso. |
| `resume` | Recibe `op`, `reason` y `stopped=true` tras constatar la detención anterior. |
| `reconcile` | Regenera vistas, detecta vencimientos y pone el proyecto en pausa si el turno expiró. Con `revalidate=true` y `task` puede devolver una integración modificada a revisión. |
| `validate` | Comprueba coherencia del estado, responsables, versiones y vistas generadas. |
| `reteam` | Recibe `op`, `reason` y un `brief` completo tras una nueva inspección. Solo entre tareas y fuera de pausa. |

### Ejemplo de turno

Consulta `status` y toma los valores reales de `task.id`, `task.phase` y `task.owner`. Genera un secreto privado para el turno con `python -c "import secrets; print(secrets.token_hex(32))"`. Sustituye los marcadores en los siguientes ejemplos. No añadas los archivos de solicitud al repositorio.

```json
{"op":"ped1-def-inicio","action":"claim","task":"PED-1","phase":"define","profile":"review","actor":"coordinacion","run":"def-01","secret":"<64 caracteres hexadecimales aleatorios>"}
```

Envía la solicitud mediante `python dotkit.pyz step --repo RUTA --input -`. Conserva el valor privado `token` de la respuesta. El estado guarda su huella. Si omites `secret`, el programa genera un token y lo devuelve una única vez. Una repetición sin secreto no puede recuperarlo.

```json
{"op":"ped1-def-fin","action":"finish","task":"PED-1","run":"def-01","token":"<token del turno>","evidence":"Se comprobarán -1, 0 y 3 sin cambiar la firma de quantity."}
```

Repite el patrón con el perfil y la fase de cada nuevo turno. Usa un nuevo `run` para cada ejecución y un `actor` estable para la misma persona o agente. Un fallo técnico utiliza `action=fail` y evidencia del fallo. Un rechazo técnico de la entrega utiliza `decision=reject`, lo que conserva el revisor.

| Fase | Requisitos adicionales de la entrega |
|---|---|
| `define` | Confirma los criterios registrados y la estrategia de prueba en `evidence`. |
| `execute` | Incluye `sha` con el commit completo, descendiente de la versión anterior y con cambios efectivos. Si hay varios responsables, entregan por orden. |
| `verify` | Incluye `sha` igual al entregado, pruebas en `evidence` y `decision` con `approve` o `reject`. Con un rechazo, `fixes` permite especificar solo los perfiles ejecutores que deben corregir. |
| `close` | Ejecuta el cierre después de integrar. El programa consulta el destino real y verifica ascendencia e igualdad del árbol. |

### Consulta especializada

Entre turnos de `execute` o `verify`, usa `step` con `action=claim`, la fase y el perfil responsables vigentes, un actor asesor distinto y los campos adicionales `advice` (identificador único de la consulta), `topic` (tema sin datos confidenciales) y `sha` (versión actual completa). La consulta ocupa un turno con vencimiento y consume una ejecución. El motor reserva margen para completar el ciclo.

Termina la consulta con `step` y los campos habituales `op`, `task`, `run`, `token`, `evidence` y `action=finish` o `action=fail`. El asesor solo aporta un diagnóstico. La fase, la responsabilidad y la composición del equipo se conservan.

## Límites y recuperación

- La rama `team-state` contiene `.team/state.json` como única fuente de estado. `config.json`, `TEAM.md`, `BOARD.md`, `BACKLOG.md` y `DECISIONS.md` de la misma carpeta se generan en el mismo commit. Nunca los edites a mano ni mezcles esta rama con la del producto. La actualización comprueba el commit anterior de forma atómica.
- El piloto requiere un coordinador de confianza y permisos de escritura controlados. Las identidades son declaradas por el coordinador. El kit comprueba separación y continuidad de IDs, sin autenticar por sí mismo a la persona que usa cada uno. La revisión debe proceder de otra ejecución o persona real.
- Cada clon que revise necesita tener disponible el commit de la entrega. Utiliza el flujo de ramas o PR ya autorizado para compartirlo. El motor no publica código del producto, abre PR ni fusiona cambios por su cuenta. La integración debe conservar el commit aprobado mediante avance rápido o merge con ascendencia. Un squash o rebase que sustituye el SHA no permite el cierre automático.
- Si el destino ya contiene la entrega pero cambió el árbol, libera el turno de cierre con `fail` si estaba reclamado y pide `reconcile` con `revalidate=true`. Se exige otra revisión sobre ese nuevo SHA. Una reversión completa a la base se bloquea.
- Ante un fallo de conexión, consulta el estado antes de repetir. Ante caducidad, detén o confirma la finalización del proceso antiguo antes de reanudar. Una pausa invalida el permiso lógico de entrega, sin matar procesos del equipo. Los límites duros de ciclos o ejecuciones detienen el piloto para intervención humana. El motor no reinicia esos contadores para sortear un rechazo.
