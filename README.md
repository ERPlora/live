# erplora-live

Paquete Python compartido por el Hub (`ERPlora/hub`) y el SaaS (`ERPlora/saas`) (nació en la fase 1, ronda 11). Reúne lo que las dos
plataformas hacen igual: operaciones declaradas con `@operation` (lecturas en `queries.py`,
escrituras en `services.py`), rutas django-ninja ligadas a esas operaciones, outbox y aviso tras el
COMMIT (`LISTEN/NOTIFY`), consultas vivas por SSE (`/api/live`), servido de la SPA con el
manifiesto de Vite y CSP con nonce. El diseño está en
`plans/vamos-a-centrarnos-en-cryptic-abelson.md` del repo `ERPlora/docs` (§4.1 y §4.2).

Es un repo propio (`ERPlora/live`, distribución `erplora-live`) con su `uv.lock`; el paquete importable
se llama `live`.
Lo usan los dos proyectos por igual: el Hub enchufa su ámbito (en la fase 1 era el primer rótulo del Host;
desde la tenencia, `use_hub`) y el SaaS el suyo (el usuario); el resto (`live.spa`, `live.csp`, los checks y el
`runserver`) es común. Nace como repo git propio (PLAN §16.4); el monorepo va a una issue.

## Contrato (resumen; detalle en el plan §4.1 y en PLAN §16.2)

- **Operaciones**: `@operation("<app>.<entidad>.<acción>", kind="query"|"command", permission, input,
  output, expose_api=False, ai=…, confirm=…, not_for_models=…, database=True)`; `query` solo en `queries.py` (transacción `READ ONLY`,
  `statement_timeout` 5 s), `command` solo en `services.py`. Cada uno puede ser un fichero o un paquete de un nivel
  (`services/<módulo>.py`, `queries/<módulo>.py`) cuyo `__init__.py` importa cada submódulo: importarlo es lo que
  registra sus operaciones, y `live.E021` avisa del submódulo que nadie importa. Ningún submódulo se llama
  `services` ni `queries` (`live.E022`). Con `database=False` la operación no toca
  ninguna BD y corre **sin** transacción (lo que espera a la red, p. ej. la respuesta de otro servicio: la
  espera no retiene una conexión); conserva el permiso, el gancho `LIVE["operation_database"]` y la salida
  validada, y una consulta a cualquier BD, un evento o un `on_commit` dentro es `LiveMisuse`. Cada ruta ninja llama a `run_operation`
  con `operation_id` = nombre de la operación; OpenAPI en `/api/openapi.json` y Swagger en `/api/docs`.
  Lo que hace una pantalla lo hace también el asistente: una operación con ruta ninja o consulta viva
  (`live.screens.on_screen`) y con un permiso que declara una app (`declared_permissions()`) es herramienta sin
  escribir `ai=`, y el modelo lee el primer párrafo de su docstring, en inglés. `ai=` dice lo que eso no dice:
  - `AI(description=…, risk="normal"|"high", preview=None)`: una descripción mejor, un riesgo alto (`high` pide teclear
    una palabra) o una herramienta sin pantalla;
  - `Hidden(reason=…, risk=…)`: la única manera de dejar fuera algo con pantalla, con un motivo de `live.hidden.REASONS`:
    `secret` (contraseña, PIN, clave), `health` (dato de salud), `system` (tarea del sistema o puerta pública sin
    sesión), `empties_business` (vacía el negocio) o `identity_document` (documento de identidad). Conserva su `risk`:
    una automatización nunca hace sola lo que es `high`, sea herramienta o no.

  Lo que se resuelve antes de ejecutar una operación con el sí de una persona no es texto para el modelo y tiene su
  propio sitio: `confirm=Confirm(risk="high", preview=…, check=…, approved_as=…, summary=…, items=…, in_person=…,
  yes_permission=…)` (`live.confirm`). `live` lee `risk` y `preview`; lo demás lo lee el proyecto. Y
  `not_for_models="<motivo>"`, de los mismos `REASONS`, dice que no se ofrece a ningún modelo sin escribir `ai=`. Quien
  lo lee usa `Operation.confirmation`, que toma `confirm=` o, si no está, lo que diga `ai=`; decirlo en los dos sitios
  es `LiveMisuse`.

  Lo que no tiene pantalla y no lleva `AI(...)` es una pieza interna y no se marca. `INTERNAL` y un `dict` con
  `description` son las declaraciones de antes y siguen valiendo hasta que ninguna app las escriba: `Operation.ai_spec()`
  lee un `dict` sin descripción, con «Not an assistant tool…»/«System only…» o en
  una operación que solo corre la plataforma (sin permiso o con uno que ninguna app declara)
  como `INTERNAL`. Una herramienta puede decir además lo que una persona escribiría en el chat para pedirla: `AI(…, asks={"en":
  (…), "es": (…)})` (frases naturales y ambiguas, como las dice la gente: «créame un producto», «súbele el precio al
  café», «what did I sell today?»; nunca el nombre de la operación); el `dict` lo acepta en su clave `"asks"` y
  `live.assistant.asks_of(op)` lo lee de las dos formas, limpio (nada si `ai_spec()` es `INTERNAL`). La selección de herramientas las pesa y la QA del
  asistente sale de ellas (ver «Asistente»). Y dice, si su nombre no lo dice, qué otras acciones hace: `AI(…,
  does=("set", "update"))` (verbos de `live.assistant.vocabulary.VERBS`; el `dict`, en su clave `"does"`) es la regla de
  impuestos, que no se edita: crearla es lo que pone o cambia un tipo, así que «ponle el IVA a la comida» también la pide.
  Errores: `{"error": {"code", "message", "fields"?}}`; 422 `invalid_payload` con `fields`. El 404 de
  una ruta inexistente y el 405 de método equivocado (no llegan a ninguna ruta) los convierte al mismo
  sobre `live.api_errors.ApiErrorEnvelopeMiddleware` (en `MIDDLEWARE` tras auth), bajo
  `LIVE["api_prefix"]` (`/api/` por defecto); no toca JSON, streams, `/api/live` ni `/api/docs`. Los
  mensajes salen en el idioma de la petición (HTTP) o del stream (`ctx.language`, en `/api/live`).
- **Datos con permiso** (`live.sensitive`): un campo de un esquema marcado `json_schema_extra={"requires":
  "<permiso>"}` solo lo ve quien tiene ese permiso (en el Hub, el coste de un producto pide `base.view_costs`). Lo aplica
  `Operation.__call__`, por donde pasan la ruta, la suscripción viva, el asistente y las claves de API, también cuando
  una operación corre dentro de otra: la respuesta lleva el campo a nulo a quien no lo tiene, a cualquier profundidad
  (un objeto dentro de otro, una lista o un mapa de ellos), en una copia que no toca los objetos que devolvió la
  operación; una entrada que rellena un campo marcado (un filtro, una línea de una escritura) con algo distinto de su
  valor por defecto se rechaza con el mismo 403 `permission_denied` que una operación sin su permiso. La marca sale
  junto al campo en el OpenAPI. `live.E026` exige que nombre un permiso declarado y que, en una respuesta, el campo
  admita nulo.
- **Transacciones anidadas** (`live.operations.atomic`, `current_alias`): lo que un `services.py` envuelve en un
  savepoint va con `atomic()` (gestor de contexto o decorador, `savepoint` y `durable` como en Django), nunca con un
  `transaction.atomic()` desnudo, cuyo alias es `default`: con `LIVE["operation_database"]` la transacción de la
  operación no está en `default` (en el Hub, la BD del hub) y un `try: with transaction.atomic(): create…
  except IntegrityError:` abriría otra transacción en `default` y el error abortaría la de la operación. `atomic()`
  abre en `current_alias()`: lo que dice `LIVE["current_database"]` (ruta a una función sin argumentos; en el Hub:
  `base.tenancy.context.current_alias`, el alias del `use_hub` activo y `HubContextMissing` sin contexto, nunca
  `default` por omisión), si no el alias de la operación en curso y, fuera de una, `default` (el SaaS, sin tenencia).
  Dentro de una operación `database=False` es `LiveMisuse`. Lo lee al entrar en el bloque (un decorador, en cada
  llamada).
- **Después de una orden** (`LIVE["after_command"]`): ruta a una función `(operación, contexto, datos)` que corre dentro
  de la transacción de cada `command`, cuando su cuerpo ya ha contestado y antes del COMMIT. Lo que escribe y los eventos
  que registra entran con la orden o no entran, y si falla, la orden se deshace. No abre otra transacción por fuera, así
  que un corte de la BD significa lo mismo que sin ella (una orden `repeatable` se repite). Una consulta y una orden
  `database=False` no la tienen. En el Hub anota las acciones aprobables; el SaaS no la usa.
- **`live.models.UUIDModel`**: la base de todo modelo propio, con su clave UUIDv7 generada en Python y `custom_data`,
  un JSON con los datos propios del negocio en ese registro. Empieza vacío (`{}`) y lleva `db_default`, para que el
  código anterior siga insertando durante un despliegue; nada definido por la plataforma va ahí. Lo escriben las
  operaciones, nunca un formulario ni el admin (`editable=False`), y se llama «datos personalizados» en español.
- **Eventos**: `record_event(ctx, "<app>.<entidad>.<hecho>", payload)` solo dentro de un command, en su
  transacción (`live_outboxevent`); tras el COMMIT, `pg_notify(<canal del ámbito>, {"events": […]})` en
  la BD de control. `live.py` de cada app: `live("<consulta>", on=[eventos])`. En el admin de Django
  (`live.admin`, solo lectura) la sección se llama «Live»/«Tiempo real» y el modelo «outbox events»/«eventos de
  la bandeja de salida», traducidos por `live/locale/es` (`tests/test_admin.py`).
- **`/api/live`** (SSE, una conexión por pestaña): `GET /api/live?s=<base64url JSON [{id, op, params}]>`
  abre el stream con sus suscripciones; mientras sigue abierto, `POST /api/live` con
  `{token, seq, add: [{id, op, params}], remove: [id]}` las cambia (`token`, el secreto que da su `hello`; `seq`, el
  número del cambio desde 1). El POST pide la misma persona, sesión y ámbito que abrieron el stream (401 sin nadie; uno
  de otra persona o sesión no se aplica), mide el cuerpo antes de leerlo (413 `change_too_large` por encima de 7000
  bytes; 400 `invalid_change`) y responde 202. Solo se ejecuta lo añadido: lo demás sigue vivo sin volver a
  ejecutarse. El proceso que tiene el stream aplica el cambio él mismo; otro se lo pasa por `NOTIFY` en el canal propio
  del stream, con el nombre hecho de una huella del token (el token no sale en registros ni en el texto de una
  sentencia), así que no hace falta afinidad del ALB; los cambios se aplican en el orden de `seq`
  (`live.stream_changes`). Un stream que aún no oye su canal manda el `hello` sin token y su cliente lo reabre en cada
  cambio. Frames `hello {stream, token}`, `result {id, data, rev}`, `error {id, error}`, `heartbeat` (15 s) y `bye`;
  `retry: 3000`; sin `Last-Event-ID` (resultados completos al reconectar). Límites: 50 suscripciones, 256 KB por
  resultado, listas con `limit` ≤ 100. Ejecutor: 3 hilos por proceso, 1 tanda por ámbito, ráfagas de 150 ms; cada tanda
  (al abrir, tras un aviso o tras un alta) relee sesión, negocio y permisos una vez y usa una sola conexión a la base,
  que suelta al acabar (`live.batch`); si entre dos consultas otra tanda espera su ámbito o un hilo, le cede el turno y
  sigue después con el contexto ya leído. Envío solo si cambia el hash; un resultado de una suscripción quitada o
  sustituida mientras se ejecutaba se descarta, y el `error` de una que el stream suelta (permiso retirado, app apagada) lleva `dropped`, para que el cliente la vuelva a pedir con su siguiente cambio. Red de seguridad cada 300 s; si el `LISTEN` (uno por proceso, fuera de
  PgBouncer) se pierde, cada stream del proceso termina con `bye` al volver y su cliente lo abre otra vez con todo.
  Sin Redis ni Channels.
- **Eventos de fin de sesión** (`LIVE["session_events"]`, opcional; FIX-LIVE-SESSION-CLOSED-WAKES-ONLY-SESSION-LIST):
  los eventos que pueden haber terminado la sesión con la que se abrió un stream (en el SaaS,
  `accounts.session.closed`: salir, una contraseña nueva, «Cerrar las demás sesiones»). Ninguna consulta viva tiene
  que declararlos: al llegar uno al canal, cada stream relee su contexto una vez (el `refresh` del builder, en el
  mismo hilo, idioma y `enter` que una re-ejecución) y se cierra con `bye` si lanza `Unauthorized`; sus consultas no
  se re-ejecutan por él. Una ráfaga sigue siendo una pasada, y si en esa pasada se re-ejecuta alguna consulta (la que
  sí lo declara), su `refresh` es la relectura. Se nombran uno a uno, nunca por su forma: en el Hub,
  `cash_register.session.closed` y `table.session.closed` son de caja y de mesa. El Hub no lo usa: al revocar
  sesiones despierta con `"*"` (`ALL_EVENTS`), que re-ejecuta todo.
- **SPA y CSP**: `live.spa` lee el manifiesto de Vite (sin django-vite) y emite `<script type=module>` y
  `modulepreload` con nonce; en DEBUG apunta al servidor de Vite. `spa_assets(request, entry=…)` da
  otra entrada del mismo build (p. ej. `frontend/public.ts`, la web pública del SaaS, ronda 16);
  sin `entry`, la de `LIVE["spa"]["entry"]`. `LIVE["spa"]["icons"]` (opcional) declara los iconos de la
  pestaña y de la pantalla de inicio y el manifiesto web con el que el navegador instala la SPA como app
  (`{"rel": "icon" | "apple-touch-icon" | "manifest", "path": <estático>, "sizes"?}`),
  enlazados por el almacén de estáticos del proyecto y nunca por URL; sin él, ningún `<link>` (sin icono, el
  navegador pide `/favicon.ico`). `LIVE["spa"]["theme_colors"]` (opcional, `{<paleta>: {"light": …, "dark": …}}`) da
  el color de la franja de la hora de la app instalada: el HTML lleva su `<meta name="theme-color">` en la paleta y el
  modo que la SPA pintó la última vez (cookies `ep_palette` y `ep_mode`), uno por esquema con `media` mientras sigue
  al dispositivo. El modo oscuro va también en `<html>` antes de la primera pintada (la clase `ion-palette-dark`): lo
  escribe el servidor si se eligió, y un script en línea con nonce lo pregunta al dispositivo mientras se le sigue,
  porque el iPhone pinta esa franja con el fondo que la página tiene la primera vez que se pinta. `live.csp`: nonce + `strict-dynamic` +
  Trusted Types + `connect-src 'self' ipc: http://ipc.localhost`; DEBUG añade el origen de Vite solo a
  connect/style/font/img. `manage.py runserver` (hereda del de daphne) lanza Vite con HMR (`--novite`
  lo omite); `export_spa_catalog` exporta los `.po` (`djangojs`) a JSON. `with_frames(policy, *origins)`
  devuelve una copia cuyo `frame-src` admite el propio origen y los dados, sin quitar lo que ya admitía
  (`YOUTUBE_NOCOOKIE` es el del reproductor de YouTube sin cookies); `base_policy()` no lleva `frame-src`.
- **ASGI**: `live.asgi.ignore_root_path(app)` envuelve el `application` de los dos `config/asgi.py`. Daphne
  copia en `scope["root_path"]` la cabecera `Daphne-Root-Path` del cliente y Django la toma como prefijo de
  script; el envoltorio la vacía en `http` y `websocket` (`lifespan` pasa tal cual). ERPlora/hub#2, saas#2.

## Apps y metadatos (rondas 15 y 16, PLAN §20 y §21)

Toda app nuestra, del Hub y del SaaS, hereda `live.meta.LiveAppConfig` y declara ahí sus
metadatos; `live`, `ninja`, `allauth` y `django.contrib.*` no lo son. Detalle en
`superpowers/specs/2026-10-13-app-catalog-and-metadata-design.md` del repo `ERPlora/docs`.

- **`kind`**: `"platform"` (por defecto; siempre activa: `base`, `control`, `accounts`…) o `"app"`
  (un módulo de `apps/<id>/` del Hub, que un hub enciende y apaga). La carpeta = `label` = prefijo
  de las operaciones = id en `modules[]` de la foto del SaaS = `slug` de su `Module`; el código nunca
  mira la ruta del paquete.
- **Toda app**: `permissions`, un diccionario `{permiso: frase}` (`{"demo.view": _("See the items")}`): cada
  permiso (`<app>.<acción>`) con la frase que dice, en palabras del negocio, lo que deja hacer a una persona, la que
  se lee junto a su interruptor en un rol (en inglés, como fuente de i18n, con su traducción); recorrerlo da los
  permisos. Y `role_permissions` (`{"hub_manager": ["demo.*"]}`); `permissions_for_role` los une sobre todas las
  apps y expande `<app>.*`.
- **Solo un módulo** (`kind = "app"`): `icon` (Iconify con prefijo de juego, `ion:people`),
  `category` (`live.meta.Category`: `sales`, `catalog`, `people`, `restaurant` u `organization`, con
  etiqueta `en` + `es`; agrupa la página de apps del Hub), `premium` (`False` por defecto; `True` =
  necesita su derecho en la foto del SaaS), `requires` (etiquetas de otros módulos, grafo acíclico)
  y `navigation` (`Nav(id, label, icon, path, permission)`, las entradas del menú; `permission`, el
  permiso del propio módulo que abre la entrada y las pantallas de debajo de su `path`). El nombre es el
  `verbose_name`; sin versión. La página de apps del Hub pinta solo icono y nombre.
- **Solo un módulo, para la tienda pública** (ronda 16; `register_apps` los escribe en `shared.app`):
  `summary` (una línea, ≤ 120 caracteres, `gettext_lazy`), `description` (un párrafo),
  `verticals` (ids de vertical; de ellos se derivan las plantillas por vertical) y `listed` (`True`
  por defecto; `False` lo saca de la tienda, como `apps/demo`).
- **Solo un módulo, para el Inicio del Hub** (ronda PLAN-HUB 2026-10-21, los «hooks» del manifiesto
  viejo sin manifiesto; los agrega `base` con `base.setup.status`, `base.widget.list` y
  `base.bell.counters`): tres listas de dataclasses congeladas, como `Nav`, vacías por defecto.
  - `setup: list[SetupStep]`, los pasos de «Termina de configurar tu negocio»: `key`, `operation`
    (una consulta de su propio `queries.py`), `title` y `route`, obligatorios; `description`, `icon`,
    `params`, `configured_when` (lista de `SetupCheck(field, truthy=… | equals=…)` sobre la primera
    fila del resultado; vacía = basta con que haya fila), `permission` (la que hace falta para
    configurarlo), `countries` (ISO 3166-1 alfa-2; vacío = todos), `order`, `required` (`True` por
    defecto = funcional; `False` = recomendado; el nivel legal lo da `base`) y `refresh_on`.
  - `widgets: list[Widget]`, los paneles del tablero: `key` y `title`; `icon`, `category`, `size`
    (`WIDGET_SIZES`: `sm`, `md` por defecto, `lg`), `permission`, `verticals` (vacío = todas),
    `default`, `refresh_on` y, o bien `kind` (`WIDGET_KINDS`: `kpi`, `stat`, `sparkline`,
    `bar-list`, `timeline`, `chart`) con `operation`, `params`, `map` (prop → campo) y `options`, o
    bien `component` (un componente Vue de `frontend/components/` del módulo, sin `.vue`).
  - `bell: list[BellCounter]`, los contadores de la campana: `key`, `operation` (su primera fila
    trae `count`), `route` y `label`; `icon`, `params`, `permission` y `refresh_on`. Cada uno puede
    decir además su gravedad (`severity`: `danger`, `warning` o `info`), su titular (`title`), una
    frase con la consecuencia (`body`) y el texto de su botón (`action_label`), textos traducibles que
    se rellenan con `%(count)d` (un plural, con `ngettext_lazy(…, "count")`), y `due`, el campo de esa
    primera fila con su plazo (una fecha y hora ISO). Lo que no declara lo pone quien lo enseña.
- **Solo un módulo, para los avisos del dispositivo** (ronda PLAN-HUB 2026-10-23; los rellena `base`
  con `base.notice.list` y la shell los da una vez por dispositivo con el aviso del sistema de la app
  nativa): `notices: list[DeviceNotice]`, vacía por defecto. `key`, `operation` (una consulta de su
  propio `queries.py` cuyas `rows` dicen qué pasó, lo más nuevo primero, cada una con `id` y el
  instante `at`), `title` (lista de plantillas de `str.format` sobre los campos de la fila; gana la
  primera con todos sus campos rellenos) y `route` (la pantalla que abre el toque, también plantilla),
  obligatorios; `body` (partes que se juntan con « · », las que tengan todos sus campos rellenos),
  `when` (lista de `SetupCheck` sobre la fila: solo las filas que las cumplen son de este aviso),
  `params`, `permission` y `refresh_on`.
- **Solo un módulo, para el cobro de Ventas**: `checkout: list[CheckoutStep]`, vacía por defecto, los pasos que el
  módulo añade a la hoja **Cobro**, entre el importe y los medios de pago (la propina, por ejemplo). `key` y
  `component` (el componente Vue de `frontend/components/` del módulo que pinta el paso, sin `.vue`), obligatorios, y
  `permission` (quien no lo tiene no ve el paso). Ventas monta los pasos de los módulos encendidos sin saber cuáles son,
  y el componente lee y escribe con las operaciones de su propio módulo. Lo que un paso añade a un cobro se cobra con la
  venta pero aparte de su total: nunca es precio ni lleva impuestos. Si lo que el módulo guarda con la venta vuelve al
  cliente cuando la venta se devuelve entera (la propina), `returned` nombra una consulta del módulo que recibe
  `sale_id` y da en su primera fila `amount` (en unidades menores) y `label`: Ventas lo suma a lo que su ventana de
  devolución dice que vuelve.
- **Un módulo o una app de plataforma, para su ayuda**: `help: Help | None`, `None` por defecto. Declararla
  (`help = Help()`) dice que la ayuda de la app está lista; los vídeos son opcionales: `Help(videos={"es":
  "<id>"})` guarda el id del vídeo de presentación de YouTube por código de idioma, y
  `flow_videos={"<APP>-F<nn>": {"es": ["<id>", …]}}`, los de los vídeos cortos de cada tarea, por id de flujo y
  después por código de idioma, uno o varios por idioma. Que el id de flujo exista en el `WORKBOOK.md` de la app lo
  comprueba el proyecto que lo publica, no `live`.
- **Lectura**: `all_live_app_configs()` devuelve todas las apps nuestras instaladas (permisos,
  routers); `module_configs()`, solo las de `kind = "app"` (menú, página de apps, foto del SaaS, y
  sus `setup`, `widgets`, `bell`, `notices` y `checkout`); `declared_events()`, los eventos que declara la lista `ALL` del
  `events.py` de cada app nuestra (sin `events.py` o sin `ALL`, ninguno).
- **Checks** (`live.checks`, etiqueta `live`, registrados al arrancar la app `live`; corren con
  `manage.py check` y `runserver` y miran siempre todas las apps nuestras):
  - `live.E001`: `kind` no es `"platform"` ni `"app"`;
  - `live.E002`: un módulo sin `icon`;
  - `live.E003`: un módulo cuya `category` no es un `Category`;
  - `live.E004`: `requires` nombra algo que no es un módulo (una app de plataforma como `base`, o una
    etiqueta que no existe);
  - `live.E005`: un ciclo en `requires` (un error por ciclo);
  - `live.E006`: una app de plataforma no deja en su valor por defecto `requires`, `category`,
    `premium`, `navigation`, `summary`, `description`, `verticals`, `listed`, `setup`, `widgets`,
    `bell`, `notices` o `checkout` (se compara con el valor por defecto, no con «verdadero»: `listed` vale `True`); los pasos
    de plataforma de `base` los pone `base.setup.status`, no su `LiveAppConfig`;
  - `live.E007`: un módulo sin `summary`, con un `summary` de más de una línea o de más de 120
    caracteres, sin `description` o con un `verbose_name` de más de 80 (medidos en inglés; el `es`
    lo valida `register_apps`);
  - `live.E008`: un id de `verticals` que no casa `^[a-z][a-z0-9]*(_[a-z0-9]+)*$`, pasa de 50
    caracteres (`hub_template_<vertical>` cabe en 63), es `test` (reservado) o se repite; o
    `verticals` no es una lista;
  - `live.E009`: `setup`, `widgets`, `bell`, `notices` o `checkout` no es una lista (o tupla) de su dataclass;
  - `live.E010`: el `operation` de un paso, panel, contador o aviso, o el `returned` de un paso del cobro, no es una
    consulta (`kind="query"`) declarada del propio módulo (su prefijo es el `label`); un panel por `component` puede no
    tenerlo;
  - `live.E011`: su `permission` no es uno de los `permissions` del módulo (`None` = sin permiso);
  - `live.E012`: su `refresh_on` no es una lista, o nombra un evento que ningún `events.py` declara
    en `ALL` (`declared_events()`);
  - `live.E013`: una `key` que no casa `^[a-z][a-z0-9_]*$` o que se repite en su lista (la misma
    `key` en dos listas vale);
  - `live.E014`: un panel con `kind` y `component` a la vez, sin ninguno de los dos, con un `kind`
    que no está en `WIDGET_KINDS` o con `kind` y sin `operation`;
  - `live.E015`: un panel con un `size` que no es `sm`, `md` ni `lg`;
  - `live.E016`: un `configured_when` que no es una lista de `SetupCheck`, o una condición sin
    `field` o sin exactamente uno de `truthy` y `equals`;
  - `live.E018`: un aviso del dispositivo cuya consulta no responde una lista `rows` (o `items`) de
    filas con `id` y `at`; un `title` vacío o que no es una lista de textos, un `body` que no es una
    lista de textos, una `route` que no empieza por `/` (o empieza por `//`); una plantilla rota, con
    un campo posicional, anidado, con atributo o índice, o que nombra un campo que la fila no tiene
    (medidas en inglés); o un `when` que no es una lista de `SetupCheck`, o una condición sin
    exactamente uno de `truthy` y `equals` o sobre un campo que la fila no tiene;
  - `live.E017`: una herramienta del asistente sin descripción (ni en su `ai=` ni, si se abre por defecto, en su
    docstring), un `risk` que no es `normal` ni `high`, un `Hidden` con un motivo fuera de `REASONS`, o un `ai=` que no
    es `AI`, `Hidden`, `INTERNAL` ni un `dict`;
  - `live.E019`: `LIVE["session_events"]` no es una lista (o tupla), o nombra algo que no es un evento que declare
    la lista `ALL` de algún `events.py` (`declared_events()`; `"*"` tampoco).
  - `live.E020`: una herramienta de una app listada en el ajuste de Django
    `LIVE_ASSISTANT_ASKS_REQUIRED` (tupla de etiquetas; por defecto `()`) sin `asks` en `en` y en `es` con al menos
    `MIN_ASKS` (2) frases distintas cada uno (sin contar mayúsculas ni espacios), o con una frase vacía, que no es
    texto, igual a su propio nombre (el de la operación o el de la herramienta) o de más de `MAX_ASK_CHARS` (120)
    caracteres; o el propio ajuste que no es una tupla de etiquetas o que nombra una app sin operaciones (una errata
    dejaría pasar todo). Una app se lista cuando todas sus herramientas las dicen: los cientos del Hub no se migran de
    una vez. La que se abre por defecto (con pantalla y permiso de una app) puede no decir ninguna; si dice alguna, se
    comprueba igual.
  - `live.E021`: un submódulo del paquete `services/` o `queries/` de una app instalada que nadie importó al
    arrancar (lo importa el `__init__.py` del paquete): sus operaciones no estarían registradas. No cuentan los de
    tests (`test_*`, `*_test`, `conftest`) ni los subpaquetes (`@operation` rechaza una operación en ellos); uno
    privado (`_comun.py`) sí: si nadie lo importa, sobra o esconde una operación.
  - `live.E022`: un submódulo o subpaquete del paquete `services/` o `queries/` que se llama `services` o `queries`.
    `@operation` solo ve el nombre del módulo, y `<app>.queries.services` no se distingue de una app `<app>.queries`
    con su `services.py`: un comando ahí pasaría por bueno.
  - `live.E023` (`live.checks_help`): un `help` que no es un `Help`, con un vídeo (el de presentación o el de un
    flujo) bajo un idioma que no está en `settings.LANGUAGES` o con un id que no es el de un vídeo de YouTube (11
    caracteres: letras, cifras, `-` y `_`), o con los vídeos de un flujo que no van por idioma o, en un idioma, que no
    son una lista.
  - `live.E024` (`live.checks_bell`): un contador de la campana con una gravedad que no es `danger`, `warning` ni
    `info`, un `title`, `body` o `action_label` que no es un texto, o un `due` que no nombra un campo de la respuesta
    de su consulta (de sus filas, si las lista).
  - `live.E025` (`live.checks_nav`): una entrada del menú de un módulo sin `permission`, o con uno que el
    módulo no declara en `permissions`. Fuera de un módulo (el panel del SaaS), `Nav` puede no llevarlo.
  - `live.E026` (`live.checks_sensitive`): un campo marcado con `requires` (en la entrada o en la respuesta de una
    operación, a cualquier profundidad) que no nombra un permiso, que nombra uno que ninguna app declara o que, en una
    respuesta, no admite nulo (`int | None`), que es lo que recibe quien no tiene el permiso.
  - `live.E027` (`live.checks_permissions`): una app que declara sus `permissions` sin un diccionario (una lista), o
    un permiso sin su frase (vacía, en blanco o que no es un texto). Vale para toda app, también las de plataforma.
  - `live.E028`: un paso del cobro (`checkout`) cuyo `component` no es el nombre de un componente: empieza por
    mayúscula y lleva solo letras y cifras, sin `.vue` ni ruta. Si el fichero existe no lo mira `live`, cuyos checks no
    leen ficheros.

  Los checks de los hooks (de `live.E009` a `live.E016`, `live.E018` y `live.E028`) viven en `live.checks_hooks`, que
  `check_app_metadata` llama para cada módulo. Necesitan las operaciones y los eventos registrados, cosa que
  `LiveConfig.ready` hace antes de cualquier check. La app de pruebas (`tests/testapp`) es un módulo
  (`kind = "app"`) con `icon`, `category`, `summary`, `description` y `verticals`, un paso del cobro y un paso, un panel y
  un contador sobre su consulta `testapp.thing.list` y su evento `testapp.thing.created` (su
  `events.py`), para pasarlos.
- **Routers**: `live.ninja.mount_app_routers(api)` monta en la raíz de la API el `router` del `api.py`
  de toda app nuestra (de plataforma o módulo), en el orden de `INSTALLED_APPS`, y devuelve sus
  etiquetas; la que no tiene `api.py` se salta y un `api.py` sin un `Router` de ninja en `router` lanza
  `LiveMisuse`. Lo usan `config/api.py` del Hub y el del SaaS (PLAN §20.7).

## Catálogo compartido y markdown (ronda 16, PLAN §21)

- **`live.shared_catalog`**: el contrato del esquema `shared` de la BD `saas`. Modelos abstractos
  `AbstractApp` (`shared.app`) y `AbstractAppDoc` (`shared.app_doc`, clave UUIDv7, FK relativa a
  `App`) y las tablas citadas `APP_TABLE` y `APP_DOC_TABLE`. El SaaS los concreta como dueño
  (`apps/` del SaaS, con la restricción `shared_app_doc_app_lang_unique` y sus migraciones) y el Hub
  como espejo `managed = False` (`shared/` del Hub). `shared.app` lleva también `videos`, el vídeo de
  YouTube de la app por idioma (su `Help.videos`), que la ficha pública de la app enseña, y `flow_videos`, los
  vídeos cortos de cada tarea por id de flujo y por idioma (su `Help.flow_videos`), que su documentación pública
  enseña junto a cada tarea; y `shared.app_doc`, el `custom_data` de `UUIDModel`. Cambiar una
  columna es expand/contract entre los dos repos: una nueva lleva `db_default`, porque el SaaS la migra
  antes de que se despliegue el Hub que la escribe; `tests/test_shared_catalog.py` fija las columnas.
- **`live.markdown.render_markdown(text, *, image_base="")`**: markdown a HTML limpio (`markdown` +
  `nh3`, la lista blanca del SaaS viejo), ```` ```mermaid ```` como `<pre class="mermaid">`, `id` en
  los títulos (`toc` con `slugify_unicode`) e imágenes solo de `docs/img/` de la app, reescritas a
  `image_base`; cualquier otro origen quita la `<img>` y sin `image_base` no queda ninguna.
- **`live.markdown.render_typed_markdown(text)`**: lo que una persona escribe en un formulario (el «Sobre nosotros» de
  la página web del Hub), en CommonMark (`markdown-it-py`), como en los comentarios de GitHub: una lista puede ir
  justo debajo de una frase y cada salto de línea escrito es un salto de línea. La misma lista blanca de `nh3`, sin
  imágenes. Los documentos siguen con `render_markdown`, que pide una línea en blanco antes de una lista.

## Ficheros de una lista y PDF (`live.list_files`, `live.pdf`)

- **`live.list_files`** escribe una lista como la descarga una persona: `csv_file`, `excel_file` y `pdf_file` reciben
  una `Table` (título, las líneas que el PDF pone bajo el título, las cabeceras, las filas y el `Writing` del
  proyecto) y devuelven los bytes del fichero. Cada celda va como lo que es: texto, cifra, importe (`Money`, en
  céntimos de su moneda), día, momento, hora o sí/no. El CSV sale con la marca BOM que Excel necesita y con un
  apóstrofo delante de lo que una hoja de cálculo ejecutaría como fórmula (`text_cell`); el Excel (XlsxWriter) guarda
  las cifras como cifras y los días como días, con la cabecera fija; el PDF es una tabla A4 (apaisada a partir de
  ocho columnas) que repite sus cabeceras en cada página y nunca se sale de ella: un número, un estado o un día van
  enteros mientras quepan, y si no caben todos se parten las palabras más largas (`live.list_columns`). Lo que ocupa
  cada texto se mide con la letra del propio PDF (`live.pdf.character_widths`), no se calcula por número de letras. `file_name` y `sheet_name` dejan un texto como nombre de
  fichero y de hoja válidos.
- **Lo que dice en palabras es del proyecto** (`Writing`): las unidades de un importe, cómo se escribe un importe,
  una cifra y un momento, y el formato de Excel de un importe. El Hub los escribe como CLDR, en la moneda del
  negocio; el panel pondrá los suyos. Sí y No van traducidos en el catálogo de `live`.
- **`live.pdf.render_pdf(html, stylesheets=…)`** imprime una página entera con WeasyPrint sin salir a la red: solo
  acepta imágenes `data:`. `live.pdf.character_widths(caracteres, stylesheets=…)` dice cuántos milímetros ocupa cada
  carácter con esa hoja de estilo, medido en una página de WeasyPrint. Es la única biblioteca de PDF de los dos proyectos para lo que se diseña como página
  (facturas, informes, listas); el proyecto que imprime instala Pango y HarfBuzz en su imagen, y sin ellos todo lo
  demás sigue funcionando porque WeasyPrint solo se carga al pedir un PDF.

## Asistente (`live.assistant`, PLAN §30 y plan 2026-10-30 del asistente del SaaS §2)

Las mecánicas del asistente que no dependen de la pasarela, las mismas en el Hub y en el panel del SaaS:
`catalog(ctx, active_labels=…, not_from_chat=…, approvable=…)` (las herramientas de la persona: operaciones con
`AI`, de las apps encendidas, con su permiso), `relevant(tools, texts, language, always=…, app_words=…, synonyms=…,
howto=…)` (solo las que nombran sus palabras y como mucho `MAX_TOOLS`, 20; sin modelo ni red: las raíces de las palabras de la pregunta en español o inglés,
`stem`/`stems`, con sus sinónimos del negocio, `SYNONYMS`, contra la app, el nombre, la descripción y los datos que toma
cada herramienta; pesa más la acción pedida, `VERBS`, sobre la cosa que se nombra; live#16; detalle abajo), `tool_spec` (la herramienta como la toma la pasarela, con su esquema de entrada sin los `title` que escribe pydantic, que repiten el nombre de cada dato y pesan en cada llamada; la tarjeta los sigue leyendo de `input_schema`), `card(op, arguments, language,
words)` (la tarjeta de una escritura) con `confirmed` y `CONFIRM_WORD`, `invalid_arguments` (los datos que la operación
rechazaría vuelven al modelo antes de dibujar la tarjeta, salvo la escritura peligrosa que no nombra registros,
`blocked`; live#17), `declined` (lo que oye el modelo de una tarjeta respondida sin un sí: que la persona dijo que no y la tarjeta está cerrada, «Cancelar todo» con `stopped`, o una escritura que no se hace desde el chat, en el sobre de un error de operación, `refusal`), `run_tool` (ejecuta como la persona; un resultado de más de `MAX_RESULT_CHARS`, 16.000 caracteres, porque viaja de nuevo en cada llamada siguiente, guarda las filas enteras que caben de su lista más larga y añade `cut`, que dice cuántas de cuántas y cómo leer el resto: el `offset` siguiente si la herramienta pagina, o que acote la petición; sin lista que acortar, o si ni una fila cabe, cada texto más largo de lo que cabe guarda sus primeros caracteres y dice cuántos de cuántos, y el resto de la respuesta llega entero; si ni así cabe, llegan sus primeros caracteres dentro de un texto, con `cut`: el modelo siempre recibe JSON válido; con `zone`, sus instantes en ese reloj, y con `money`, cada importe marcado `money` como lo escribe el proyecto, que recibe el importe en su unidad menor y la moneda que nombra su objeto (ninguna: la del negocio) y devuelve el texto de sus pantallas, «3,60 €», porque el modelo no ve el esquema de la respuesta y repite la cifra tal como la lee; y, en `screen_names`, el nombre que dan sus pantallas a cada valor de lista cerrada de la respuesta, en el idioma de la persona, una sola vez por dato y valor, bajo la ruta del dato: `{"rows.lifecycle_stage": {"lead": "Contacto"}}`, con la misma etiqueta que dice la tarjeta, `choice_label`, para que el modelo no escriba el código; también un sí o no cuyos dos valores nombra su app en `choices`: `{"track_stock": {"true": "Control de stock: activado"}}`; se añade antes del recorte y no aparece si ningún valor tiene un nombre que diga más que su código), `preview` (la
lectura que nombra `AI.preview`) y `rounds`/`MAX_ROUNDS`. Cada proyecto dice los datos con sus palabras (`Words`: momento,
registro, importe, nombre de la app); `PlainWords` no lee nada (euros con 2 decimales, UTC con los formatos de
Django del idioma, el registro fuera de la tarjeta). Las del Hub (zona y moneda del negocio, `refers`) viven en su
`base/assistant.py`.

`live.assistant` es un paquete, un módulo por responsabilidad (live#141): `tools` (qué operación es herramienta, su
nombre, su descripción y su esquema), `vocabulary` (los verbos y las palabras con que se lee una frase), `stemming`
(raíces y frases), `reading` (`asked`), `ranking` (`relevant`), `fields` (qué es cada dato de una escritura), `cards` (la
tarjeta, `Words`), `declining` (`declined`), `cutting` (`within`: un resultado largo, a lo que cabe), `screen_names` (el nombre en pantalla de cada valor de lista cerrada de un resultado) y `running` (`run_tool`, `preview`, `rounds`). Todo se importa de `live.assistant`, que reexporta lo
que leen el Hub, el SaaS y el resto de live (`tests/test_assistant_exports.py`); un test que sustituye una función
la parchea en el módulo que la llama (`assistant.ranking.asks_of`, `assistant.cards.choice_label`), no en el paquete.

`relevant` pesa lo que la gente dice para pedir una herramienta (sus `asks`, en cualquier idioma) como su descripción:
1 por cosa nombrada.

**Cómo lee una frase** (`asked(texts, synonyms)` → `Asked`; todo determinista y en milisegundos con ~750 herramientas):

- **Raíces** (`stem`): un imperativo con sus pronombres es su verbo («cóbrale», «súbele», «dime», «descárgame» →
  «cobra», «sube», «di», «descarga»); un verbo guarda raíz de tres letras («sube», «subir» → «sub»); un verbo inglés
  pierde la consonante doblada con su final («tagged» → «tag»). Las palabras de dos cosas no comparten raíz: «tablet» no
  es «table», «compartido» no es «company», «peluquería» no es «peluquero», «carta» no es «cart», «contrato» y
  «contraseña» no son «control», «recibo» no es «recibir», «registro» no es «register», «settings» no es «set», «comensal»
  no es «comentario» ni «comenzar», «listo» no es «lista» (live#54), «disponible» no es «dispositivo» (live#47),
  «sella» no es «sell», «existir» («existing») no es «existencias», «producción» («production») no es «producto»,
  «comprueba» no es «compra» (live#71), «recordatorio» no es «record» ni «recordar» (y es «reminder»: live#89), y
  «ficha» (la del cliente) no es «fichar» salvo al empezar una orden («ficha la entrada de Ana»; igual «reserva una mesa»).
- **Verbos** (`VERBS`): una frase de varias palabras cuenta seguida y sus palabras no piden otra cosa («get rid of» es
  borrar, nunca `get`; «set up» configura, nunca `set`; «add up» y «¿cuadran?» comprueban, no añaden; «cambia el
  nombre» y «ponle de nombre» renombran; también con lo que se nombra en medio, «pon al dispositivo que uso ahora el
  nombre «Barra»» o «cámbiale a la tablet el nombre», siempre que el nombre lleve su artículo y no diga por dónde se
  busca la cosa: «con el nombre», «de nombre» no renombran; live#47), de que el verbo no lleve detrás su propio objeto
  («cambia el precio del café muestra el nombre del cliente»: lo nombrado va tras «a», «al», «for», «on»; live#59) y
  de que en medio no empiece otra orden: en «cámbiale al café el precio y dime el nombre del cliente» el nombre es de
  «dime» y «cambia» sigue cambiando; otra orden empieza tras «y», «e», «luego», «después», «también», «and», «then»,
  «also» o con sus pronombres («dime», «búscame», «dame», «show me», «tell me»), y en cualquier otro sitio un verbo es
  de la cosa: «ponle a la primera lista el nombre «Verano»», «change for the price list the name» y «change for
  register 2 the name» renombran; live#57, live#59). «Ponle», «añade», «apunta» y «mete» añaden
  (`add`); «registra» y «registrar» apuntan algo nuevo o lo añaden a lo que hay (`create`, `add`: decide lo nombrado,
  «registra un cliente nuevo», «registra una salida de 15 € en el turno»; live#95), y el inglés «register» crea sin
  añadir, porque también es la caja («close the cash register»); los dos dan de alta (`register`) solo lo que la orden
  registra («registra esta tablet como Barra»; una tablet nombrada como sitio, «registra en esta tablet una salida…»,
  no), nunca justo antes de «que» (un hecho) ni de «desde», «con», «on» o «from» (con qué se hace: «registra desde esta
  tablet una salida…») y, en inglés, solo donde empieza la orden y no ante su número («register this tablet», no
  «open the register on this tablet» ni «register 2: close it»; live#117); «exporta», «descarga», «download» exportan; «saca»
  (y «sácame», «sacar») exporta o imprime (`export`, `print`: decide la cosa), salvo de dinero dicho con su moneda
  justo detrás o tras de dónde sale («saca 15 € de la caja», «saca de la caja 15 €», «saca 50 euros del cajón», y en
  inglés «take 15 € out of the till», «take out 15 €»): entonces apunta el dinero que sale (`add`; en español nombra
  además la «salida», que el inglés ya dice con su «out») y no actúa sobre lo que va detrás («para comprar hielo» no
  es una compra que buscar); un número sin moneda dice cuántos («saca 2 copias del tique», «take 5 out of stock»;
  live#118); «importa», «súbeme», «upload» importan; «borremos todos sus
  datos» y «erase» borran del todo
  (`erase`); «empieza» y «start» abren; «sienta», «sentar» y «seat» abren una mesa o vuelven a sentar una cuenta aparcada
  (`open`, `restore`: decide la cosa nombrada), y sus formas se nombran juntas aunque la raíz las separe («sienta»,
  «sentar»); «traslada», «transfiere» y «transfer» transfieren (`transfer`), y los «comensales» son los `guests`
  (live#48); «anota» y «anotar» (y «apunta», «apuntar»: live#80) apuntan algo nuevo, le añaden a lo que hay o
  escriben en ello (`create`, `add`,
  `update`: decide lo nombrado, «anota una cita para Ana», «anótame dos cafés en la cuenta», «anota en la cita de Ana
  que use mascarilla»); su `update` escribe en una cosa nombrada o en lo que se apunta (todo lo que se nombra tras el
  verbo salvo el sitio, lo que va tras «en», «de», «a» con su artículo: «de la caja», «en su ficha», «del», «al»;
  «apúntale a Ana el nuevo teléfono», «apunta el número de teléfono de Ana»), nunca en un ajuste que solo toma lo que
  se nombra de paso («anota una salida de 15 € de la caja» apunta un movimiento, no cambia los ajustes de la caja;
  live#88). Dichos justo antes de «que» («registra que…», «apunta que…», «anota que…», «añade que…»), apuntan lo que
  ha pasado: siguen pidiendo `create` y `add` (la nota de «apunta que Carmen prefiere las mañanas»), y cuando el hecho
  es lo que hace otra herramienta —trata de lo que nombra la acción de una herramienta y ninguna escritura pedida actúa
  sobre ello— lo que nombra no es un dato que tomen («registra que entran 20 cafés a 0,55 € la unidad» recibe la
  mercancía; la cantidad no es la de una línea de la cuenta ni la de un producto nuevo). Si trata de otra cosa, sus
  datos siguen diciendo qué escritura lo apunta («apunta que el viernes vienen 6 a cenar a nombre de Luis» es una
  reserva; live#116). El pasado compuesto en plural de un verbo en «-ar» («han entrado», «habían entrado») se lee
  también como su presente, dicho delante y sin quitar lo dicho («entran han entrado»): nombra lo que nombra el
  presente y es sobre lo que actúa el verbo que lo apunta («apunta que han entrado 12 unidades de tarta» recibe la
  mercancía, como «apunta que entran…»); no si lo que entra, dicho justo detrás o tras dónde entra, es dinero («han
  entrado 100 €», «han entrado en caja 100 €»), ni si ese presente pide una acción («han cuadrado» no es «cuadran»), ni
  en una pregunta («¿quiénes han entrado alguna vez?»), y el singular («ha entrado» es «entra») y los participios en
  «-ido» se leen como se dicen (live#122). «Entran», «entra» y «entrado» con dinero justo detrás o tras dónde entra
  («apunta que entran 100 € en el turno», «anota que ha entrado 100 € en caja», «han entrado en el turno 100 €»)
  nombran la caja, nunca lo que el proyecto nombra con ellas (la mercancía que recibe el Hub), y no son la cosa sobre la
  que actúa la orden: apuntan el dinero que entra en la caja; lo que entra sin moneda sigue siendo lo que era («entran
  12 unidades de tarta», live#123), y
  «retira» y «retirar» lo quitan, lo retiran o lo retiran
  como permiso (`delete`, `remove`, `retire`, `withdraw`: decide la cosa nombrada, «retira la mesa 90», «retira el
  dispositivo», «retira su consentimiento»; en inglés, «retire» y «withdraw»), también con sus pronombres
  («anótalo», «retírala»; live#64); «aprueba», «rechaza», «solicita» (y «solicito», «pido»; nunca «pide» ni «pedir»,
  que en una mesa son lo que pide el cliente), «confirma» y «da de baja» piden su acción (`approve`, `reject`,
  `request`, `confirm`, y `terminate` o `withdraw`: dar de baja a alguien del negocio o de la publicidad; su «baja»
  sigue nombrando la baja), en infinitivo, como orden, en primera persona y con sus pronombres («apruébasela», «dale de
  baja»); «desactiva», «deshabilita», «apaga», «activa», «reactiva», «habilita» y «enciende» («apaga» y «enciende»:
  live#79; en inglés «turn off», «switch off», «turn on» y «switch on»: live#82) apagan o encienden y también
  desactivan o activan (`disable` y `deactivate`, `enable` y `activate`: decide la cosa nombrada; «activo» no, que es
  lo que algo está), y una app se enciende o se apaga cuando la orden la nombra («activa las ventas», «activa otra vez
  las ventas»), no cuando se nombra para qué es otra cosa, tras «para» o «for» («vuelve a activar Mayorista para las
  próximas ventas»: la tarifa; live#50). Lo que un interruptor apaga o enciende es lo que se nombra tras el verbo hasta
  lo que dice de qué o para qué es («los recordatorios» de «desactiva los recordatorios de las citas», «the
  appointment reminders», `Asked.switched`); si el catálogo no lo nombra como cosa más que por una app, es la cosa
  del interruptor de esa acción cuyas `asks` lo dicen junto con la app nombrada a su lado: «desactiva los
  recordatorios de citas» apaga la receta («apaga la receta del recordatorio de citas») antes que la app de Citas, y
  «desactiva al cliente Ana» no sube el interruptor de un empleado cuyas `asks` solo dicen «Ana», y una palabra
  que dicen las `asks` de los interruptores de varias cosas («de momento», «por ahora») no es la cosa de ninguno
  (live#89); «vacía», «asigna», «canjea» (y «gasta», «consume»), «retén» y «libera» (y «suelta») piden su acción
  (`clear`, `assign`, `redeem`, `hold`, `release`; en inglés «clear» o «empty», «assign», «redeem», «hold» y
  «release»); «archiva» no, que también es guardar un documento («archiva el documento que te adjunto»), y archivar un
  servicio ya llega por el nombre de su herramienta; borrar, quitar o eliminar lo que una herramienta vacía es vaciarlo
  solo cuando es lo que la orden quita («borra el enrutado de los zumos»; «quita el vino de la cesta» no vacía la
  cesta); «aparta» no es retener, que también aparta una mesa. «Empty», «clear», «hold», «release», «vacía» y «suelta» piden su acción solo donde empieza
  la orden (al principio, tras un saludo o un «can you», o tras «y»): en otro sitio dicen cómo es algo o lo nombran
  («delete that empty check», «la venta suelta», «drop the hold on table 6»; live#67); «ponme la
  app»,
  «instala» encienden; «how many» y «cuántos» cuentan (`count`, `list`, `stats`). «How», «which»,
  «cómo» y «cuál» ya no son el verbo «listar». Un verbo no nombra cosas salvo por sus sinónimos («cobra» nombra la
  venta; «show me», «dame», «dime», «give me», «tell me» no nombran nada). Un infinitivo tras «sin», también con sus
  pronombres, dice lo que no se hace y no se pide («borra el grupo sin cambiar los pedidos», «sin quitarle el PIN»; como
  «without changing» en inglés; live#60): ni verbo, ni objeto de la orden, ni frase de renombrar, y nombra solo por sus
  sinónimos («sin cobrar» sigue nombrando la venta); el mismo verbo dicho en otro sitio de la frase sí se pide. Igual
  el infinitivo tras «ni» cuando un «sin» va antes en la frase («sin tocar caja ni cambiar importes», «ni borrarla»;
  live#74); sin «sin» delante, o con un «no» entre el «sin» y el «ni», «ni» es «ni siquiera» y el verbo se pide
  («no sé ni cambiar el precio», «tengo una mesa sin cobrar y no puedo ni cerrar la caja»). También es «ni siquiera»
  sin ese «no» cuando tras su infinitivo va «poder» o «conseguir» conjugados, o «dejar» tras a quién deja («me deja»,
  «nos dejó»; «lo dejo» no), sin un infinitivo propio detrás y antes de un «si», «que», «porque», «pero» o «cuando» («tengo una
  mesa sin cobrar, ni cerrar la caja me deja», «ni cancelar la reserva pudo»; live#86); «…ni cambiar importes si
  puede», «…cuando puedes» y «…y así puedo cuadrar la caja» siguen sin pedir «cambiar». Eso solo en una queja: si
  antes del «sin» ya se pidió una acción (un verbo o una frase de verbo que no sea lo que no se hace), el «ni» sigue
  con lo que no se hace aunque detrás vaya «me deja» o «puedo» («quiero cerrar la caja sin contar ni cambiar el fondo
  y no me deja», «anula el pedido sin cobrar ni imprimir el ticket me deja el camarero»; live#93). Una coma antes de un «ni»
  que sigue a un «sin» no corta la frase («sin tocar caja, ni cambiar importes» se lee igual que sin ella; live#81); un
  punto, sí, y sin «sin» delante la coma corta como siempre («cámbiale el precio, ni el nombre»). Tampoco se pide lo que alguien dice que hará, tras «'ll» o «will» («knock 60% off the wine, I'll approve it», «we
  will open»): nombra como cualquier palabra. Y un «sí» que solo confirma («sí, confírmalo», «vale, confirmo», «yes,
  confirm it») contesta a lo pedido antes y no pide ni nombra nada: tras «cancela la reserva de Ana», la cancelación
  sigue primera (live#50).
- **Preguntas**: una pregunta (palabra interrogativa con tilde, que empieza por una o por un auxiliar inglés, o con sus
  signos) pide saber aunque nombre un verbo («do I need a customer to charge?»): sus lecturas van primero y lo que nombra
  ese verbo es de lo que pregunta (`Asked.about`: «what can customers pay with?» → las formas de pago). Nunca es pregunta
  una frase que es una orden: tras saludos y palabras de petición empieza por un verbo que hace algo («hola, ¿puedes
  cobrar la mesa 4?», «hey charge table 4?», «cobra la mesa 4 y dime cuánto es», «do a refund»). Un «que» sin tilde solo
  pregunta con signos («dice que sí», «anula el ticket, que me equivoqué» no preguntan). «Can you…?» y «¿puedes…?» son
  peticiones: piden hacer. El texto se normaliza (NFC) antes de buscar las tildes.
- **Cómo se hace**: «how do I…», «¿cómo se…?», «¿cómo invito…?», también tras «dime», «explícame» o «tell me»
  («tell me how to…»), dan `HOWTO_POINTS` a las herramientas de `howto=`, la
  búsqueda en la documentación de cada proyecto (Hub `base.docs.search`, SaaS `assistant.docs.search`): llega por ser
  una pregunta de cómo se hace, no solo por estar en `ALWAYS`.
- **Pesos**: una cosa nombrada vale 2 en la entidad de la herramienta o en lo que su acción toca (`create_folder` toca
  una carpeta; lo que va tras `for`/`by`/`from` solo dice para qué, 1), y 1 si solo nombra su app: el nombre de una app
  desempata, nunca ahoga lo pedido («customers» ya no da puntos a toda la app de clientes). Si la pregunta no nombra la
  cosa de ninguna herramienta, la app nombrada por su nombre es la cosa de sus herramientas («¿qué hay en la cocina?»,
  «abre la caja con 100 €»); al lado de una cosa nombrada («el registro de eventos») solo desempata. La acción pedida sobre la
  cosa nombrada suma 9, y 3 más si esa cosa es lo primero que nombra la orden desde su verbo (`Asked.objects`: «crea la
  carpeta Facturas» crea una carpeta, no una factura). En un verbo que mete o apunta algo («anota», «apunta», «añade»,
  «mete», «registra»), el sitio dicho antes con su artículo o determinante («en el turno», «a la cuenta de la mesa 4», «del turno»)
  no es lo que toca: lo es lo primero que se nombra después en una frase propia, tras un artículo, un determinante o un
  número («anota en el turno una salida de 50 €» apunta el movimiento, igual que «anota una salida de 50 € en el
  turno»; si no se nombra nada así, el sitio sigue siendo lo que toca: «anota en la cita de Ana que…»; live#94). En los
  demás verbos el sitio dicho antes sigue siendo lo que tocan («borra del historial la cuenta»). Una escritura de otra
  cosa no suma si alguna herramienta hace eso a lo que la orden toca («reserva una mesa» no trae las altas de la
  plantilla; «create a 10% discount» sí trae las altas, porque ninguna herramienta crea un descuento); una lectura sin
  cosa nombrada suma 1 solo si se nombra su app
  (los «cuántos» no levantan todas las listas), y un dato por el que filtra no es lo que lee. Encender o apagar algo
  que una escritura toma la cambia («turn off the alerts» → `accounts.preferences.update`); una escritura de una cosa
  nombrada tras el verbo trae la lectura que la encuentra («borra el cliente Ana»).
- **Sinónimos del proyecto** (`synonyms=`): `SYNONYMS` guarda solo lo que una palabra significa en cualquier negocio.
  Lo que significa solo en un proyecto lo pasa ese proyecto en cada turno y en su QA, nunca se fija en `live`: «cuenta»
  es la cuenta de una mesa en el Hub (`(("cuenta", "check", "tab", "order"),)`) y la cuenta de la persona en el SaaS
  (`(("cuenta", "account"),)`). Un grupo admite frases («foto de perfil»). Una palabra que nombra una cosa en cualquier
  negocio va en `SYNONYMS` con su inglés aunque un menú la diga: «regla» es `rule` (live#73), y sin eso solo nombraba la
  app cuyo menú dice «Reglas», que al lado de otra cosa nombrada («la regla de los productos») ya no era la cosa; igual
  «método» es `method` (live#79): solo nombraba la app cuyo menú dice «Métodos», y al pedir «vuelve a activar el método
  de pago de Bizum» encender Pagos iba antes que reactivar el método. «Modo oscuro», «modo claro», «tema oscuro» y
  «tema claro» son el tema (`theme`) que toman las preferencias de la persona, como «dark mode» y «theme» en inglés:
  «desactiva el modo oscuro» cambia las preferencias antes que cualquier interruptor (live#91); «tema» y «modo» a
  secas no, que también son el asunto y una manera («de modo que»).

**QA del asistente, derivada de las operaciones** (`live.assistant_qa`; plan 2026-10-31 del conocimiento y la QA del
asistente), en dos capas:

1. **Determinista, en cada PR** (sin modelo ni red): `misses(tools, *, language, top=10, app_words=…, always=…,
   synonyms=…, howto=…, own_asks=True)` pasa cada `ask` del idioma de cada herramienta del catálogo por el mismo
   `relevant` de un turno (con las `always`, `app_words`, `synonyms` y `howto` del proyecto) y devuelve, ordenadas por
   herramienta y frase, las `Miss(tool_name, ask, position)` cuya herramienta no sale entre las `top` primeras
   (`position` desde 1, o `None` si ni se ofrece; `top` entre 1 y `MAX_TOOLS`). Las funciones leen `language` sin región
   (`base_language`: `es-ES` → `es`). `relevant` lee las `asks` de cada herramienta una vez por operación (caché), no en
   cada turno. `uncovered(tools, language)` lista, ordenadas, las herramientas sin `asks` en ese idioma.
   Con `own_asks=True` la frase cuenta para su propia herramienta, así que llega diga lo que diga (cambiar las `asks`
   de una herramienta por palabras sin relación sigue pasando). **Los tests por app usan `own_asks=False`**: cada frase
   se ordena sin ella misma (la herramienta conserva sus otras `asks` y su descripción, como encontraría la frase nueva
   de una persona), así se mide que las frases generalizan. `report(tools, language, top=10, *, app_words=…,
   always=…, synonyms=…, howto=…)` da, por herramienta y ordenado, un `Reach(tool_name, asks, own, unseen, own_within,
   unseen_within)`: la posición de cada frase con su propia frase y sin ella, y cuántas entran en las `top` primeras de
   cada modo, para el resumen de cobertura del test. Esta capa prueba que las frases de la gente llegan a la
   herramienta entre cientos, no que el modelo la llame.
2. **Con el modelo real** (Playwright en el Hub y el SaaS): `export_catalog(tools, language)` da cada herramienta,
   por nombre y serializable a JSON, con `name`, `tool_name`, `app_label`, `kind` (`read`/`write`), `permission`,
   `risk`, `description`, `asks` (las del idioma) e `input_schema`; de ahí la QA escribe sus propias frases por rol.

El Hub y el SaaS las llaman con su catálogo real (`catalog(ctx, …)`) como cada rol: lo que un rol no puede hacer ni
está en su catálogo.

## Slugs reservados

`live.slugs` es la **única** regla del slug de un hub (el primer rótulo de `<slug>.erplora.com`) y la
**única** lista de nombres reservados, para el Hub y el SaaS (Ioan, 2026-10-13; PLAN §16.14).

- **Regla**: `HUB_SLUG_RE` (`^[a-z0-9]([a-z0-9-]{1,61}[a-z0-9])?$`): minúsculas, cifras y guiones, sin
  guion al principio ni al final; 3–63 caracteres; nunca empieza por `xn--` (punycode).
- **Reservados** (`RESERVED_HUB_SLUGS`): palabras de sistema. Los nuestros son `hubs` (host de
  plataforma: el admin del Hub para el staff, ronda 13, PLAN §18) y `pre` (entorno de preproducción
  del equipo: `pre.erplora.com` y sus hubs en `*.pre.erplora.com`, 2026-10-14); `hub` sigue reservado
  y el resto son nombres bloqueados para que ningún cliente los tome. Para añadir uno se edita esta lista, no se
  copia en otro sitio.
- **API**: `validate_hub_slug(slug)` devuelve el slug o lanza `ValueError` con el código (`reserved`,
  `invalid_format`, `too_short`, `too_long`, `punycode`); `is_reserved_hub_slug(slug)` (sin distinguir
  mayúsculas); `hub_slug_validator` para `validators=[…]` de un campo de modelo o formulario
  (`ValidationError` con ese código y mensaje en `en` + `es`). No uses `RegexValidator(HUB_SLUG_RE)`:
  su `$` admite un salto de línea final.
- **Mínimo en local**: `LIVE["hub_slug_min_length"]` (3 por defecto). Solo el desarrollo local lo baja
  a 1 (`1 if DEBUG else 3`), porque los hubs de demo son `a` y `b`; producción aplica 3. La expresión
  admite 1 carácter o 3–63, nunca 2.
- TLS: certificado comodín `*.erplora.com`; no hay límite de hubs.

## reCAPTCHA Enterprise (formularios públicos)

`live.recaptcha` comprueba que quien envía un formulario público es una persona, con reCAPTCHA Enterprise por
puntuación: invisible, sin casilla ni puzle (Ioan, 2026-10-22). Hoy lo usa el SaaS.

- **Ajustes** (`LIVE["recaptcha"]`): `enabled` (apagado por defecto), `project` (`erplora`), `site_key` (pública,
  la que carga `enterprise.js`), `api_key` (secreta, la de la API REST de las evaluaciones; nunca va al registro),
  `min_score` (0–1, por defecto 0.5), `fail_open_on_unavailable` (las acciones que dejan pasar cuando no se puede
  preguntar a Google; por defecto `login`, `login_code` y `mfa_authenticate`) y `endpoint` (opcional; por defecto
  el de Google para `project`). Encendido sin `project`, `site_key` o `api_key`, con `min_score` fuera de 0–1 o con
  `fail_open_on_unavailable` que no sea un conjunto de nombres, es `LiveMisuse`.
- **`verify_or_raise(request, token, action)`**: pide a Google la evaluación del token (`assess`, `urllib`, 5 s
  como mucho, con la dirección y el navegador del visitante) y devuelve la `Assessment(score, valid,
  action_matches, reasons)` o lanza `RecaptchaFailed` (400 `recaptcha_failed`, mensaje en `en` + `es`, el sobre
  de la API). Rechaza sin token (sin llamar a Google), token no válido, token de otra acción y puntuación por debajo
  de `min_score`. Si no se puede preguntar a Google (tiempo agotado, red, 5xx, respuesta ilegible; un 4xx también,
  con CRITICAL `recaptcha.misconfigured`: clave, cuota o facturación), falla cerrado salvo en las acciones de
  `fail_open_on_unavailable`: la entrada y sus segundos factores, que ya protegen la contraseña o el código y sus
  límites, pasan con un ERROR `recaptcha.unavailable` y una cuenta por acción (`unavailable_counts()`), para que una
  caída de Google no deje fuera a nadie, tampoco al personal. Un veredicto de Google sigue rechazando ahí. Apagado,
  deja pasar todo y lo avisa una vez por proceso.
- **`site_key()`**: la clave pública para la página, vacía si está apagado (sin script ni token).
- **`with_recaptcha(policy)`**: una copia de la CSP con lo que piden los scripts de Google (`script-src`
  `www.google.com/recaptcha/` y `www.gstatic.com/recaptcha/`, `frame-src` `www.google.com/recaptcha/` y
  `recaptcha.google.com/recaptcha/`, `connect-src` `www.google.com/recaptcha/`) y, si la política tiene Trusted
  Types, la política `goog#html` que crea su script.

## Un corte de la base de datos (`live.database_cut`, PLAN-DB ronda 2026-11-04e, punto 5)

Un reinicio del escritor, un mantenimiento de AWS o el cambio de Blue/Green cortan las conexiones o dejan la base en solo
lectura unos segundos. Un proyecto lo pide nombrando `LIVE["database_cut"]`; sin ese ajuste, un corte sigue siendo el error
que era. El SaaS lo pide desde saas#284 y el Hub desde hub#831:

```python
LIVE = {"database_cut": {"wait_seconds": 20, "no_wait_prefixes": ("/internal/", "/webhooks/", "/readyz")}}
MIDDLEWARE = ["<salud>", "live.database_cut.DatabaseCutMiddleware", ...]  # el primero tras las comprobaciones de salud
DATABASES["default"]["OPTIONS"]["pool"]["check"] = ConnectionPool.check_connection


def server_error(request):  # handler500 del proyecto; la página 503 sin procesadores de contexto: leen la base
    if (cut := current_cut(request)) is not None:
        return marked(JsonResponse(cut.envelope(), status=cut.status), cut)
```

- **Qué es un corte** (`is_cut`): una conexión perdida o rechazada, un pool sin nada que dar, `25006`, `57P01`, `57P02`,
  `57P03` y la clase `08`. Un `statement_timeout`, un deadlock o un fallo del programa no lo son.
- **Qué se repite**, y solo esto: una lectura; un comando cuyo cuerpo no llegó a correr; un comando con `repeatable=True` si
  el corte llega antes de enviar el COMMIT; una petición entera cortada antes de su vista, o de método seguro que no empezó
  ningún comando. Un corte mientras se envía el COMMIT deja el resultado sin saberse: nada lo repite.
- **`repeatable=True`** es la palabra del comando de que no toca nada más que su base. Nunca uno que cobra, numera o llama
  a un tercero en su cuerpo: ese responde 503 y la persona comprueba.
- **Quién espera:** la operación de una ruta en `run_operation`, fuera de su transacción (sin conexión ni plaza de
  `operation_database`); lo demás en el middleware, que lee la respuesta que `handler500` marca; un flujo vivo, en
  `live.executor`, como cualquier fallo pasajero. El tope es el de la petición entera.
- **Pasado el tope, o si no se puede repetir:** 503 con `Retry-After`, nunca un 500. El código dice cuál de los tres es, cada
  uno con su texto en `en` y `es`: `database_unavailable`, no se aplicó nada (vuelve en un momento); `database_answer_lost`,
  se aplicó y solo se perdió la respuesta (recarga para verlo); `database_outcome_unknown`, nadie puede saberlo (comprueba si
  se guardó).
- **Se aplicó y se perdió la respuesta:** un corte fuera de toda operación en una ruta de la API cuyo único comando hizo el
  COMMIT (o respondió, si no tiene base), como la escritura de la sesión tras la vista. Una ruta solo escribe por sus
  operaciones, así que lo que cortó fue la respuesta. Una página puede escribir fuera de ellas, y más de un comando, uno que
  falló o cualquiera dentro de la transacción de otro lo dejan sin saberse.
- **Dentro de la transacción de otro** (un `transaction.atomic()` de la ruta alrededor de su operación), el corte deshizo
  toda esa transacción: ningún intento de la operación vale por sí solo, así que no se espera ni se repite, y lo que
  significa es lo de la petición entera.

## Cómo se prueba

Los tests van con pytest + pytest-django contra Postgres 17 (nunca SQLite). Se corren **desde la
carpeta del paquete**, con su propio `.venv` y su `uv.lock`; vale igual con el repo suelto
(`ERPlora/live`) que como submódulo de `hub` o `saas`:

```bash
uv sync            # crea el .venv del paquete con sus dependencias y el grupo dev
uv run pytest -q   # crea la BD test_hub y corre la suite
```

Hace falta un Postgres. El de `erplora-next` vale tal cual: desde su raíz, `docker compose up -d
postgres` (jamás `down -v`). Si no, cualquier Postgres 17 apuntado con las variables `DB_NAME`,
`DB_USER`, `DB_PASSWORD`, `DB_HOST` y `DB_PORT` (por defecto `hub`/`hub`/`hub`/`127.0.0.1`/`5432`,
las del `compose.yaml`). Los ajustes de prueba están en `tests/settings.py` y la app mínima de
apoyo en `tests/testapp/`.

### Tamaño de los ficheros y límites de las funciones

La suite comprueba también la regla de tamaño y responsabilidad única:

- `tests/test_file_size.py`: ningún fichero versionado `.py` pasa de 500 líneas físicas (los de tests, bajo
  `tests/` o llamados `test_*.py` o `conftest.py`, de 1.000), sin contar las migraciones, y ningún script `.sh` pasa
  de 100: el que necesita más se reescribe en Python. Un `.sh` de pruebas, bajo `tests/` o llamado `*.test.sh`,
  llega a 1.500. Los que se pasan
  están en `.file-size-allow`, una línea por fichero (`<líneas> <ruta> #<issue>`, con su número exacto de líneas).
  Un fichero de la lista se puede modificar sin partirlo, pero no pasa de su número: lo que el cambio añada va a un
  módulo nuevo, y el cambio que lo encoge baja su número al nuevo. La lista solo encoge: frente a la de
  `origin/main` no gana rutas ni sube números, y un fichero que vuelve a caber o que ya no existe sale de ella. Los
  topes tampoco suben ni desaparecen frente a `origin/main`; el cambio que baja uno regenera la lista, con cada
  fichero como mucho en su tamaño de `origin/main`. Sin `origin/main` (un clon sin ese ref) el test falla:
  `git fetch origin main` antes de la suite.
- `tests/test_function_limits.py` corre `ruff check` con solo `C901` (complejidad ≤ 10), `PLR0911` (≤ 6 retornos),
  `PLR0912` (≤ 12 ramas), `PLR0913` y `PLR0917` (≤ 5 argumentos, salvo en tests), `PLR0915` (≤ 50 sentencias) y
  `RUF100`. Las funciones que hoy se pasan llevan `# noqa: <regla>`, y `RUF100` hace fallar el que sobra. `ruff
  format` no cambia nada (`[tool.ruff.format] exclude = ["*"]`). A mano: `uv run ruff check`.
- El mismo `tests/test_function_limits.py` corre complexipy: ninguna función pasa de complejidad cognitiva 15, la
  medida de Sonar, que pesa el anidamiento que la ciclomática no ve. La configuración está en `[tool.complexipy]` de
  `pyproject.toml` (sin las migraciones, y sin que valga un comentario para saltárselo). Las funciones que ya se
  pasaban están congeladas con su puntuación en `complexipy-snapshot.json`, la lista de complexipy: una función que
  se pasa sin entrada, o que puntúa más que la suya, falla, y también una entrada que puntúa más que su función o
  cuya función ya no existe, hasta que `uv run complexipy` la baja o la quita. La lista solo encoge: frente a la de
  `origin/main` no gana entradas ni puntos. Una entrada se reconoce por el nombre de su función, así que la sigue si
  la función se mueve a otro módulo. A mano: `uv run complexipy`.

### Comprobaciones antes de subir

```bash
git config core.hooksPath .githooks   # una vez por clon, cuando su HEAD ya trae .githooks/
scripts/checks.sh fast                # lo mismo que corre el gancho, a mano, sobre el árbol de trabajo
```

`scripts/checks.sh fast` pasa en unos segundos, sin red ni base de datos, `tests/test_file_size.py` y
`tests/test_function_limits.py`, con sus listas de excepciones, que solo encogen. Su salida dice qué fichero incumple
y por qué.

El gancho `.githooks/pre-push` corre primero el `pre-push` global de la máquina, con los mismos argumentos y la misma
entrada, y después `scripts/checks.sh fast` sobre cada commit que se sube, sacado en un worktree temporal con el
entorno de Python de este checkout (`.venv`, o el de `UV_PROJECT_ENVIRONMENT`): se comprueba lo que se sube, nunca el
árbol de trabajo. Un rojo para el push, y no hay variable para saltárselo; sin el entorno (`uv sync`) también se para.
`commit-msg`, `pre-commit` y `applypatch-msg` pasan el turno a los ganchos globales del mismo nombre, que
`core.hooksPath` dejaría de correr. La suite de GitHub vuelve a pasar estas pruebas al fusionar, así que un clon sin
el gancho no se salta nada. Sus tests: `tests/test_githooks.py` y `tests/test_scripts_checks.py`.

El ajuste vale para todos los worktrees del clon, y la ruta es relativa a cada uno: en un worktree cuya rama aún no
trae `.githooks/`, git no corre ningún gancho, tampoco los globales. Una rama que no trae `scripts/checks.sh` no se
puede subir hasta que se le mergea `origin/main`.
