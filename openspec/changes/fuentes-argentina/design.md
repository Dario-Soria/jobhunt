# Design

## Context

Ver proposal.md para el motivo. Lo que condiciona el diseño:

- Las fuentes implementan `Source.fetch(ctx)` y no tienen acceso a la base; la calificación sí, y ya tiene un paso que lee el texto completo de un aviso solo si pasó las reglas (`qualify/fulltext.py`), con tres intentos antes de descartar.
- La fuente Indeed ya usa JobSpy llamando directo a la clase del scraper, porque `scrape_jobs` se traga los errores. JobSpy está fijada en 1.5.0.
- `deliver/resolve.py` ya sabe buscar el portal de una empresa por nombre y encontrar en él un aviso por título (parecido de 0,9 o más). Hoy se usa recién al enviar, y cuando encuentra el aviso solo propone la empresa.
- `companies.yaml` es un archivo versionado; `sync_registry` lo vuelca a la tabla `companies` como activas. La tabla admite otras filas (propuestas, rechazadas).
- La calificación descarta, antes de todo, los avisos publicados hace más de `limits.max_post_age_hours` (36 hs).
- `geo_check` da por elegible cualquier ubicación que nombre Argentina, también una presencial en otra provincia.

## Goals / Non-Goals

**Goals:**

- Que LinkedIn falle a la vista: límite de ritmo y bloqueo llegan al resumen diario.
- Que el registro crezca solo, sin editar archivos versionados en cada corrida.
- No aumentar el gasto de LLM con títulos irrelevantes de una búsqueda por texto.

**Non-Goals:**

- Postular por LinkedIn, leer quién publicó el aviso o usar la cuenta del candidato.
- Adaptadores para otros portales (Workday, SmartRecruiters, Workable, Recruitee).
- Proxies o rotación de IP para esquivar el límite de LinkedIn.

## Decisions

**D1. Fuente LinkedIn sobre la clase del scraper de JobSpy, solo tarjetas.** `sources/linkedin.py` sigue el molde de `indeed.py`: instancia el scraper, lee `scraper.error` y convierte "todas fallaron" en excepción. No pide descripciones al buscar: cada descripción es un pedido más y LinkedIn frena a los pocos pedidos seguidos. Alternativa descartada: `scrape_jobs(linkedin_fetch_description=True)`, que baja la descripción de todos los resultados (unos 40 por búsqueda, de los que sirve una cuarta parte) y no informa errores.

**D2. Filtro por título en la fuente.** La búsqueda de LinkedIn es laxa: en la prueba, 137 de 174 avisos tenían títulos fuera de las listas. La fuente solo devuelve los de rol objetivo o adyacente (y descarta junior y portugués con las mismas reglas de `qualify/rules.py`). Es la única fuente con este filtro; los portales de empresas siguen dejando pasar cualquier título al puntaje.

**D3. Descripción por la página pública del aviso, en la calificación.** `fetch_description` hoy devuelve vacío para URLs de LinkedIn. Pasa a leer `jobs-guest/jobs/api/jobPosting/<id>`, que responde sin sesión, con un intervalo mínimo de 4 segundos para ese host en `http.py`. Así solo se pide el texto de los avisos que pasaron título, antigüedad y ubicación, y se reutilizan los tres intentos existentes.

**D4. Tope y rotación de búsquedas.** `linkedin.max_queries_per_run` (12 por defecto). Cada corrida arranca por la búsqueda siguiente a la última que hizo la corrida anterior (el punto se guarda en `data/linkedin_cursor.json`): así, si hay más términos que el tope o LinkedIn corta antes de terminar, ningún término queda siempre afuera. En la corrida real de prueba LinkedIn respondió 429 en la segunda búsqueda. Ante el primer error de límite de ritmo (429 o página inesperada) la fuente corta, devuelve lo que tiene y deja el error parcial en `ctx.errors`. Una búsqueda que LinkedIn corta después de haber traído avisos se da por hecha y la corrida siguiente arranca por la próxima; solo se repite la que no trajo nada. En la primera corrida real del agente LinkedIn dejó pasar una sola página (12 avisos) y cortó: repitiendo esa búsqueda, las otras once no se habrían hecho nunca.

**D5. Alta automática reutilizando el resolvedor, en la calificación.** (Dos agregados al implementar: si el aviso nombra Argentina y el del portal con el mismo título es de otro lugar, no se lo toma como el mismo aviso; y si el portal ubica el puesto fuera del alcance, el aviso se descarta antes de puntuar y la empresa queda propuesta, no activa. Una empresa anotada "sin portal" se vuelve a probar a los 30 días, y no se anota si algún portal no respondió.) Cuando un aviso que no viene de un portal soportado pasa la elegibilidad y su empresa no tiene fila en `companies`, se llama a `resolve_to_company_ats`. Si encuentra el aviso en el portal, la empresa queda `active` con `origin = 'auto'` y el aviso pasa a apuntar al portal. La identidad se confirma por el título del aviso, no por el nombre: un portal con el mismo nombre que no tiene el aviso deja la empresa `proposed`. Sin portal, queda una fila `unlisted` que evita volver a probar. El alta vive solo en la base: escribir `companies.yaml` en cada corrida ensuciaría el repositorio. Alternativa descartada: activar por nombre de portal; en la prueba varios nombres ("silver", "felix", "clara") podían ser otra empresa.

**D6. Ventana de primera lectura.** Para avisos de una empresa `active` cuya fila se creó hace menos de 3 días, el corte de antigüedad es `limits.new_company_backlog_days` (14) en lugar de 36 hs. Se decide con `companies.created_at`, sin marcar avisos. En los 37 portales sembrados, dentro de los 14 días había 129 avisos que pasaban las reglas (16 de rol objetivo o adyacente y 113 con título fuera de las listas); puntuarlos cuesta unos USD 0,15 una sola vez (USD 0,0009 por nota), así que la ventana vale para todos los títulos, igual que el resto del sistema.

**D7. Presencial fuera de Buenos Aires.** Antes del "nombra Argentina: elegible" de `geo_check`: si la ubicación nombra una provincia o ciudad argentina que no es Buenos Aires y el aviso no es remoto, se descarta cuando hay señal de presencial o híbrido (dato de la fuente, o la palabra en la ubicación o el título) y queda ambiguo cuando no hay dato. El prompt de elegibilidad del LLM pasa a aceptar presencial o híbrido solo en Buenos Aires.

**D8. Portugués por regla.** Título con marcas inequívocas de portugués (terminaciones -ção/-ções, "engenheiro", "arquiteto", "soluções", "vendas", "desenvolvedor", "sênior", "pleno") o que nombra el idioma; en la descripción, solo cuando lo pide como fluido, avanzado o nativo y no como deseable.

**D9. Siembra verificada.** Entran a `companies.yaml` los portales con al menos un aviso ubicado en Argentina o LATAM y cuya identidad se pudo confirmar (títulos de la lista pública que coinciden con los del portal, o el nombre que informa el portal). Segmento 0.

**D10. Términos de búsqueda.** `config.example.yaml` trae los términos nuevos en `search_queries`, `getonbrd_queries` y `linkedin.queries`. Como `config.yaml` del candidato redefine las dos primeras listas, se amplían ahí también.

## Risks / Trade-offs

- [LinkedIn cambia el HTML o bloquea la IP] → la fuente queda con error en el resumen diario; el resto de la corrida sigue. JobSpy sigue fijada en 1.5.0.
- [La búsqueda pública va contra las condiciones de uso de LinkedIn] → no hay cuenta involucrada; volumen bajo y sin proxies. La fuente se apaga con `sources.linkedin: false`.
- [Más avisos elegibles agotan el tope diario de LLM] → los que no entran quedan "pendiente de LLM" y se puntúan en la corrida siguiente; el filtro por título de D2 acota el volumen.
- [Un alta automática equivocada] → exige que el aviso esté en el portal; el alta sale en el resumen y se revierte con `jobhunt companies reject`.
- [La primera lectura trae avisos viejos] → tope de 14 días, igual que el que ya usa la preparación.
- [El filtro de portugués descarta un aviso en español con una palabra parecida] → solo marcas que no existen en español; hay pruebas con títulos reales en español.

## Migration Plan

Sin migración de esquema: `companies.status` y `companies.origin` son texto libre. Al fusionar, la primera corrida siembra las empresas nuevas y califica su primera lectura. Para volver atrás: `sources.linkedin: false` y quitar las entradas sembradas de `companies.yaml`.

## Ajustes después de la primera corrida real

**D11. El criterio de puntaje iguala las cuatro familias.** La instrucción del puntaje pedía pesar el trato con clientes y la preventa. Con los títulos ampliados a las familias C y D, eso le restaba puntos a los roles de constructor de IA por "no ser preventa" (Mobile First – Software Engineer, Agentic Squad: 62; Fuse – Forward Deployed Engineer: 52). La instrucción ahora nombra las cuatro familias como igual de objetivo y pide revisar los datos del candidato antes de anotar un faltante.

**D12. Segunda opinión por debajo del umbral.** El modelo chico puntúa en escalones (62, 72) y un 62 se descartaba sin revisión. `thresholds.rescue_band` (10) manda al modelo mediano los puntajes de 60 a 69; decide el segundo puntaje. En la primera corrida hubo 6 avisos en esa banda sobre 67 puntuados: unos USD 0,12 por corrida.

**D13. Intermediarias sin corte por antigüedad.** Silver.dev, Hire Hangar, Truelogic, Coderio y Anyone AI publican puestos de terceros y los dejan abiertos durante meses: 29 de los 39 avisos de Silver.dev se descartaron por viejos sin puntuarse. `limits.no_age_limit_companies` las exime del corte al calificar y al preparar. Que el puesto sigue vigente lo dice su presencia en el portal, no la fecha. Costo de la primera pasada: unos 176 avisos pasan las reglas, alrededor de USD 0,25 de puntaje.

**D14. El criterio forma parte de la huella del puntaje.** `scores.profile_hash` pasa a cubrir los datos del perfil y el texto del criterio. Un cambio de criterio hace que los descartados por puntaje que siguen en ventana se vuelvan a puntuar una vez, sin tocar los ya calificados, preparados o enviados.
