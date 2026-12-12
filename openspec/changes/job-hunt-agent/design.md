# Design

## Context

Proyecto nuevo, sin código previo (ver proposal.md - Why). Restricciones que dan forma al enfoque:

- Corre en la PC Windows del candidato (IP residencial, Chrome disponible), disparado por el Programador de tareas de Windows. La PC puede estar apagada en algún horario: cada corrida tiene que ser idempotente y retomar lo pendiente.
- Solo fuentes gratuitas. Muchas exponen JSON público (Greenhouse `boards-api.greenhouse.io/v1/boards/{token}/jobs`, Lever `api.lever.co/v0/postings/{slug}?mode=json`, Ashby `api.ashbyhq.com/posting-api/job-board/{name}`, HN vía API de Algolia); otras requieren parsear HTML.
- Autonomía nivel C con barandas, LinkedIn siempre manual (decisiones confirmadas con el candidato).
- Los datos del candidato (CV, export de LinkedIn, tokens) son privados y no salen de la PC salvo hacia los destinatarios de cada envío y la API del LLM.

## Goals / Non-Goals

**Goals:**
- Pipeline determinista y testeable para todo lo que no requiere criterio (recolectar, filtrar, deduplicar, enviar, registrar); LLM solo donde hace falta juicio (encaje, redacción, revisión).
- Que cada paso pueda reejecutarse sobre datos grabados (fixtures) sin tocar sistemas reales, igual que el harness reproducible de DevRev.
- Que el modo sombra recorra exactamente el mismo camino que el modo real, salvo el envío final.

**Non-Goals:**
- Cualquier automatización sobre LinkedIn (navegar, scrapear, enviar mensajes o postular con Easy Apply).
- Resolver o evadir CAPTCHAs u otros controles anti-bot.
- Interfaz web; la interacción es por digest de email, archivos y CLI.
- Negociar salario, agendar entrevistas o responder correos de reclutadores automáticamente (el agente detecta respuestas y avisa; no contesta).
- Fuentes o herramientas pagas.

## Decisions

### D1. Python + SQLite, un solo proceso por corrida
Python por el ecosistema (Playwright, clientes de Google y Anthropic, parsing). SQLite como estado único (empresas, avisos, scores, contactos, postulaciones, mensajes, eventos). Un lock file impide corridas solapadas.
*Alternativas:* Node (Playwright nativo, pero peor para el resto); Postgres (innecesario para un solo usuario).

### D2. Disparo con Programador de tareas de Windows (corridas 08:00 y 12:00 ART, resumen 13:00)
Corridas cortas y re-entrantes en vez de un daemon. Después del resumen de las 13:00 no corre nada programado hasta el día siguiente (pedido del candidato, 2026-12-12). Si la PC estuvo apagada, la siguiente corrida procesa todo lo pendiente; los follow-ups se calculan por fecha, no por "corrida perdida".
*Alternativas:* daemon permanente (más frágil); nube gratuita (IP de datacenter, más CAPTCHAs); rutina de Claude Code (menos predecible y difícil de testear).

### D3. Fuentes como adaptadores enchufables + registro curado de empresas
Cada fuente implementa `fetch() -> [RawJob]` y se normaliza a un modelo común (empresa, título, ubicación textual, flags remotos, URL de postulación, tipo de ATS, fecha). Las empresas de los segmentos 1–3 viven en un archivo `companies.yaml` versionado (nombre, segmento, ATS, slug, dominio); el agente puede *proponer* altas (p. ej. empresas vistas en HN/YC) pero entran al registro solo tras revisión en el digest. Respeta rate limits (Lever ≤ 1 req/s) y usa caché HTTP con ETag cuando existe.
*Alternativas:* scrapers genéricos de terceros (Apify, pagos o frágiles).

### D4. Filtro en dos etapas: reglas y después LLM chico
Reglas baratas primero (título/rol, seniority, palabras de exclusión como "US only", "must be authorized to work in the US"). Lo ambiguo (ubicación textual difusa) lo clasifica un modelo chico con salida estructurada. El scoring de encaje (0–100 + justificación + segmento) también usa el modelo chico contra el perfil estructurado. Dedup por (empresa normalizada, título normalizado) más URL canónica.

### D5. Perfil como datos estructurados, CV como plantilla
El CV maestro se transcribe a `profile.yaml` (logros con métricas, stack, proyectos, respuestas estándar: disponibilidad, zona horaria, idioma, modalidad, links). El CV adaptado se arma *seleccionando y reordenando* hechos del perfil, se renderiza a HTML y luego a PDF con Playwright. El LLM puede reformular, pero cada afirmación tiene que mapear a un hecho del perfil; el juez lo verifica.
*Alternativas:* que el LLM reescriba el PDF libremente (alto riesgo de inventar datos).

### D6. Modelos: chico para clasificar, grande para redactar y juzgar
Modelo chico de Claude (familia Haiku) para filtro ambiguo y scoring; modelo grande (familia Sonnet/Opus) para redacción y juez. Los IDs exactos y la estimación de costo se fijan al implementar, consultando la referencia vigente de la API. Se registra el costo por llamada en SQLite, con un tope diario configurable que corta la corrida si se excede.

### D7. Juez LLM con rúbrica y un único reintento
El juez recibe aviso, perfil y borrador, y devuelve `{aprobado, problemas[], afirmaciones_no_respaldadas[]}`. Criterios: especificidad (menciona algo concreto de la empresa/rol), veracidad (todo respaldado por el perfil), tono, longitud, errores de nombre/empresa. Si falla, se reescribe una vez con los problemas como feedback; si vuelve a fallar, va a la cola manual.

### D8. Envío por ATS con Playwright y adaptadores por ATS
Adaptadores específicos para Greenhouse, Lever y Ashby (formularios bastante estándar). Perfil de navegador persistente y dedicado (no el Chrome personal), modo con ventana, ritmo humano. Antes de enviar se detecta: CAPTCHA, campos desconocidos, campos sensibles (salario, visa/autorización de trabajo, declaraciones legales, demografía voluntaria). Cualquiera de ellos deriva a la cola manual con el formulario precargado y una captura. ATS sin adaptador (Workday, etc.) van directo a la cola manual.
*Alternativas:* Claude manejando el navegador (más flexible pero no determinista y difícil de testear).

### D9. Email con Gmail API desde la cuenta del candidato
OAuth con alcance mínimo (enviar + leer los hilos propios para detectar respuestas). Se guarda el `threadId` de cada envío; cada corrida busca respuestas en esos hilos y marca la oportunidad como "respondida", lo que cancela los follow-ups. El digest también se envía por Gmail API al propio candidato.
*Alternativas:* SMTP con app password (sin detección de respuestas limpia); casilla nueva (peor entregabilidad).

### D10. Descubrimiento de contactos con métodos gratuitos, priorizando referidos
Por empresa: (a) cruce con `Connections.csv` del export oficial de LinkedIn (empresa actual normalizada) para detectar referidos; (b) emails publicados en HN o en el sitio; (c) páginas de equipo/about y GitHub de la organización para identificar a quien contrata (Head of SE/FDE, VP CS, fundadores en startups chicas); (d) patrón de email del dominio + verificación (MX/SMTP cuando el servidor lo permite; los dominios catch-all quedan como "no verificado" y no reciben envíos automáticos). Planes gratuitos de Hunter/Apollo como opcionales, detrás de una clave de configuración.

### D11. Barandas centralizadas en un "gate" de envío
Todo envío (ATS o email) pasa por una única función que aplica en orden: interruptor de emergencia (archivo `STOP`), modo sombra, score mínimo, tope diario por canal, regla de un contacto por empresa cada 30 días, contacto verificado, y aprobación del juez. Si el modo sombra está activo, registra "habría enviado" con el payload completo. Valores iniciales configurables: score ≥ 75, 10 postulaciones/día, 10 emails/día, follow-up a los 6 días hábiles, máximo 1 follow-up.

### D12. Digest diario como HTML por email
Secciones: enviado hoy (o "habría enviado" en modo sombra), cola manual con links y motivo, borradores de LinkedIn para copiar, respuestas detectadas, empresas propuestas para el registro, y métricas (avisos vistos/filtrados/puntuados, costo LLM). Los datos se guardan también en SQLite para auditoría.

### D13. Secretos y datos sensibles
Claves y tokens en el Administrador de credenciales de Windows (vía `keyring`) o en `.env` excluido del control de versiones. `profile.yaml`, `Connections.csv`, la base SQLite y las capturas viven en `data/`, también excluido. Los logs no guardan tokens.

## Risks / Trade-offs

- [Mensajes de baja calidad que queman empresas objetivo] → juez + score mínimo + un contacto por empresa + una semana en modo sombra revisada antes de activar.
- [Formularios ATS que cambian o fallan en silencio] → adaptadores con verificación post-envío (página de confirmación); si no aparece, se marca "incierto" y va a la cola manual. Fixtures HTML grabados para tests de regresión.
- [CAPTCHAs / bloqueos] → IP residencial, ritmo bajo, navegador dedicado; ante CAPTCHA, cola manual (nunca evasión).
- [Afirmaciones inventadas en CV o mensajes] → perfil estructurado como única fuente + chequeo de afirmaciones del juez.
- [Fuentes que cambian formato o se caen] → adaptadores aislados; el fallo de una fuente no frena la corrida y se reporta en el digest.
- [Entregabilidad / spam del Gmail personal] → volumen bajo, emails individuales sin tracking pixels, sin adjuntos masivos (link al CV en lugar de adjunto cuando sea posible).
- [Costo de LLM] → modelo chico para el volumen, tope diario y registro de costo.
- [Respuestas falsas en preguntas de elegibilidad] → esas preguntas siempre van a la cola manual.
- [La PC apagada a la hora programada] → corridas re-entrantes; "ejecutar en cuanto sea posible" activado en la tarea.

## Migration Plan

1. Semana 0: recolección + filtro + scoring + digest (sin preparación ni envío) para calibrar fuentes y umbrales.
2. Semana 1: preparación + juez + contactos en modo sombra; revisión diaria de los "habría enviado".
3. Activación: se apaga el modo sombra primero para email y después para ATS. Rollback: crear el archivo `STOP` o volver a activar el modo sombra en la config.

## Aclaraciones surgidas al implementar

- **Cierre de avisos (D3):** "ausente dos corridas seguidas" se aplica solo a fuentes que devuelven el listado completo de un scope (boards de ATS e hilo de HN), y solo si ese scope se obtuvo bien en la corrida. Las fuentes de búsqueda (Himalayas, Get on Board, etc.) cambian el orden de sus resultados entre corridas, así que sus avisos se cierran por fecha de expiración o por no verse durante 30 días.
- **Un contacto por empresa (D11):** el ATS, el email y el seguimiento de la **misma** oportunidad cuentan como un único contacto. Lo que bloquea el plazo de 30 días es contactar a la empresa por **otra** oportunidad.
- **Países LATAM cercanos:** un aviso restringido a México, Brasil, Colombia, Chile, Perú o Uruguay no se descarta por regla. Pasa al LLM, que decide con la descripción completa.
- **CAPTCHA:** Greenhouse, Lever y Ashby cargan reCAPTCHA o hCaptcha **invisible** en todos sus formularios. Solo un desafío **visible** deriva a la cola manual; el agente nunca lo resuelve ni lo evade.
- **Campos sensibles en formularios:** salario, declaraciones legales y demografía nunca se responden. La opción `forms.leave_optional_sensitive_blank` (apagada por defecto) deja en blanco los campos *opcionales* de ese tipo; activarla requiere actualizar la spec outreach-delivery.
- **Autorización de trabajo / visa (D8, revisado):** casi todos los formularios reales la preguntan. El perfil tiene `work_authorization` con tres respuestas fijas: `authorized_in_role_country`, `requires_sponsorship` y `status`. La pregunta se clasifica en uno de esos tres tipos y se detecta si nombra un país. El llenador recibe del pipeline de envío un indicador `role_in_argentina_scope`. Es verdadero solo si el aviso pasó la elegibilidad y su ubicación es Argentina, una región que la incluye (LATAM, Sudamérica, Américas, AMER) o "anywhere"/remoto sin país. La respuesta fija se usa solo con ese indicador verdadero, una pregunta que no nombra otro país distinto de Argentina y un valor no vacío. En cualquier otro caso, la pregunta deriva a la cola manual como antes.
- **Pestaña lista para terminar a mano (D8, revisado):** el Chromium de Playwright se cierra al terminar la corrida, y en modo invisible los formularios suelen pedir un CAPTCHA al enviar. Por eso el llenador usa el Chrome instalado. Lo lanza como proceso independiente, con un perfil propio en `data/chrome-profile` y depuración remota solo en 127.0.0.1, y se conecta por CDP. Así la ventana sobrevive al proceso del agente. Cada pestaña lleva en el título el prefijo `[JH <id>]`. Si la postulación va a la cola manual, la pestaña queda abierta, con un recuadro que dice qué falta y los campos sin completar marcados. Si no, la pestaña se cierra. Al empezar la etapa de envío, el agente revisa las pestañas `[JH <id>]` abiertas: si alguna muestra la confirmación, registra el envío y la cierra. Si Chrome no está o no arranca (p. ej. una sesión sin escritorio), se usa el Chromium de Playwright como antes. La tarea programada ya corre con `LogonType Interactive`, así que la ventana aparece en el escritorio del candidato.

## Open Questions

- Valores finales de umbrales y topes (se ajustan con los datos del modo sombra).
- Horarios exactos de corrida y del digest.
- Si conviene alojar el CV adaptado como link (p. ej. Drive) en vez de adjuntarlo en emails.
