# Proposal

## Why

Dario busca un puesto remoto desde Buenos Aires como AI Solutions Engineer / Forward Deployed Engineer (o rol afín de IA, full o part time). Hoy la búsqueda manual en muchas fuentes es lenta y la aplicación "en frío" convierte poco (~2–5 % de respuesta), mientras que los referidos (~40 % a entrevista) y el contacto directo con quien contrata convierten mucho más. El mercado de roles FDE/SE de IA está creciendo rápido y premia llegar temprano a cada aviso, así que conviene automatizar ahora la detección, la preparación y el envío, concentrando el esfuerzo en pocas empresas de alto encaje.

## What Changes

- Nuevo agente local (PC Windows, ejecución programada 1–2 veces por día) con un pipeline en Python y estado en SQLite.
- Recolección periódica de avisos solo desde fuentes gratuitas: APIs públicas de ATS (Greenhouse, Lever, Ashby) sobre una lista curada de empresas, HN "Who is hiring?", YC Jobs, boards de portfolio de VCs (Getro), Get on Board, Himalayas, RemoteOK, We Work Remotely y aijobs.net.
- Priorización por segmentos confirmados: (1) plataformas de AI agents para CX, (2) Voice AI, (3) automatización agéntica / iPaaS, (4) startups YC/seed con roles "founding SE/FDE", (5) part-time / contrato en USD.
- Filtros duros de elegibilidad (LATAM / Argentina / Americas / anywhere o zona horaria compatible con EE. UU.; fuera US-only o con visa) y scoring con LLM contra el perfil del candidato.
- Preparación automática por oportunidad: CV adaptado, respuestas de ATS, email a quien contrata/fundador y borrador de mensaje de LinkedIn, siempre derivados de datos reales del CV/LinkedIn.
- Descubrimiento de contactos con métodos gratuitos y cruce con el export de conexiones de LinkedIn para detectar posibles referidos.
- Autonomía nivel C ("piloto automático con barandas"): envío automático de formularios ATS (Playwright) y emails (Gmail API), con juez LLM, límites de envío, regla de un contacto por empresa, cola manual y una primera semana en **modo sombra** (no envía nada).
- LinkedIn queda **manual**: el agente nunca automatiza acciones en LinkedIn; solo genera borradores.
- Seguimiento tipo CRM con follow-ups y digest diario por email.

## Capabilities

### New Capabilities

- `candidate-profile`: fuente única de verdad sobre el candidato (CV, perfil de LinkedIn, conexiones exportadas, preferencias y respuestas estándar) y la regla de no inventar datos.
- `job-discovery`: recolección periódica de avisos desde las fuentes gratuitas, normalización y deduplicación.
- `job-qualification`: filtros duros de elegibilidad/rol/seniority, priorización por segmento y scoring de encaje con LLM.
- `contact-discovery`: identificación de quien contrata o fundadores y de conexiones/referidos potenciales para cada empresa.
- `application-preparation`: generación de CV adaptado, respuestas de ATS, emails y borradores de LinkedIn, más la revisión por juez LLM.
- `outreach-delivery`: envío automático por ATS y email con barandas (modo sombra, límites, cola manual, CAPTCHAs y campos sensibles derivados a humano).
- `pipeline-tracking`: estado de cada oportunidad, historial de envíos, follow-ups y digest diario.

### Modified Capabilities

<!-- Ninguna: el proyecto no tiene specs previas. -->

## Impact

- Proyecto nuevo en `C:\Code\Dame trabajo Claudio` (sin código previo).
- Dependencias: Python 3.x, Playwright (Chromium), SQLite, API de Claude (Anthropic), Gmail API (OAuth de la cuenta del candidato), HTTP a APIs públicas de ATS y boards.
- Sistemas externos tocados: formularios ATS de empresas reales y la casilla de Gmail del candidato (envíos reales una vez fuera del modo sombra).
- Costo: fuentes gratuitas; costo variable de LLM a dimensionar en el diseño.
- Riesgos: reputación ante empresas objetivo por mensajes de baja calidad, bloqueos/CAPTCHAs en ATS, cambios de formato de las fuentes, y la cuenta de LinkedIn (mitigado al dejarla manual).
