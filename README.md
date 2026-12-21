# jobhunt — agente local de búsqueda de trabajo

Corre en tu PC (Windows) una o dos veces por día y hace esto:
1. Recolecta avisos de fuentes gratuitas.
2. Filtra los que sirven para alguien remoto desde Buenos Aires.
3. Los puntúa contra tu perfil.
4. Prepara CV adaptado, respuestas, email y mensajes de LinkedIn.
5. Envía con barandas.
6. Te manda un digest diario.

Diseño y requisitos: [`openspec/changes/job-hunt-agent/`](openspec/changes/job-hunt-agent/).

## Puesta en marcha (una sola vez)

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -e ".[dev]"
$env:PLAYWRIGHT_BROWSERS_PATH = ".playwright-browsers"; .\.venv\Scripts\python -m playwright install chromium
copy config.example.yaml config.yaml
```

### 1. Perfil (`data/profile.yaml`)

Es la **única fuente de hechos**: el agente nunca escribe nada que no esté acá. Partí de `profile.example.yaml`. Después validalo:

```powershell
.\.venv\Scripts\python -m jobhunt profile
```

- Para actualizarlo, editá el YAML: experiencia, bullets, proyectos y `standard_answers`.
- Los bullets van sin primera persona ("Built…", no "I built…"): se copian textuales al CV, y el perfil no carga si alguno usa "I".
- `links.show_github: false` oculta el link a GitHub en el CV.
- `skills` y `stack` son lo único que sale en la sección Skills del CV: solo tecnologías, herramientas, lenguajes, plataformas y dominios técnicos. Los procesos y formas de trabajo ("Proof of Concept", "Pre-Sales Engineering") van en `practices`: el agente los usa como hechos, pero no los lista como habilidad. Una empresa donde trabajaste no puede ir como habilidad; el perfil no carga.
- Las certificaciones llevan el emisor aparte, `{name: ..., issuer: ...}`, y el CV las muestra como "Nombre (Emisor)".
- Las respuestas estándar vacías hacen que esas preguntas vayan a la cola manual.

### 2. Conexiones de LinkedIn (para detectar referidos)

1. En LinkedIn, andá a **Yo → Configuración y privacidad → Privacidad de datos → Obtener una copia de tus datos**.
2. Elegí **Conexiones** y pedí el archivo. LinkedIn lo manda por email en unos minutos.
3. Descomprimilo y copiá `Connections.csv` a `data/Connections.csv`.
4. Repetilo cada tanto para mantenerlo al día.

El agente **nunca** navega ni automatiza LinkedIn; solo lee ese archivo.

### 3. Claude (puntaje y redacción)

Necesita una clave de API de Claude. Se genera en console.anthropic.com → API Keys y empieza con `sk-ant-api`. Cargala con entrada oculta: queda en el Administrador de credenciales de Windows, nunca en archivos.

```powershell
.\.venv\Scripts\python -m jobhunt set-key
.\.venv\Scripts\python -m jobhunt check-llm
```

Alternativa: la variable de entorno `ANTHROPIC_API_KEY`, que tiene prioridad.

Sin credenciales, el agente recolecta y filtra por reglas, pero no puntúa ni prepara nada. El tope diario de gasto está en `llm.daily_budget_usd`.

### 4. Gmail (envío de emails, detección de respuestas y digest)

1. En Google Cloud Console, creá un proyecto y habilitá **Gmail API**.
2. Creá un **OAuth client ID** de tipo *Desktop app* y bajá el JSON a `data/google_client_secret.json`.
3. Completá `gmail.sender` y `gmail.digest_to` en `config.yaml`.
4. Autorizá (abre el navegador una vez):

   ```powershell
   .\.venv\Scripts\python -m jobhunt gmail-auth
   ```

   El token queda en el Administrador de credenciales de Windows. Los permisos son mínimos: enviar y leer metadatos de los hilos.

Sin Gmail, el digest queda en `data/digests/` y los emails van a la cola manual.

### 5. Resumen diario por mail

Todos los días a las 13:00 te llega un mail con cada corrida del día, la de las 08:00 y la de las 12:00 (bien, con errores, falló o no corrió), lo que hizo el agente y lo que quedó pendiente. Si una corrida falla, además llega un aviso en el momento (uno por día).

1. Poné tu Gmail en `gmail.sender` de `config.yaml`.
2. Creá una contraseña de aplicación en https://myaccount.google.com/apppasswords (requiere verificación en 2 pasos).
3. Corré esto y pegala cuando la pida (no se ve al escribir; queda en el Administrador de credenciales y te llega un mail de prueba):

```powershell
.\.venv\Scripts\python -m jobhunt mail-setup
```

Para verlo sin mandarlo: `jobhunt report --no-send` (queda en `data/reports`). Si un día no te llega el resumen, la PC estaba apagada o falló el envío: mirá `data/logs`.

### 6. Programarlo

```powershell
.\.venv\Scripts\python -m jobhunt schedule
```

Registra la tarea "jobhunt" a las 08:00 y 12:00 y la tarea "jobhunt-report" (resumen diario) a las 13:00, con "ejecutar en cuanto sea posible". Después del resumen no corre nada más hasta el día siguiente: si la PC estaba apagada y una corrida programada arranca pasadas las 13:00, se omite. Para quitarlas: `jobhunt schedule --remove`.

Los navegadores de Playwright se instalan dentro del proyecto, porque la tarea programada no siempre ve los de `%LOCALAPPDATA%`:

```powershell
$env:PLAYWRIGHT_BROWSERS_PATH = ".playwright-browsers"; .\.venv\Scripts\python -m playwright install chromium
```

## Uso diario

| Comando | Qué hace |
|---|---|
| `jobhunt run` | Corrida completa (es lo que corre la tarea programada) |
| `jobhunt run --stages collect,qualify,digest` | Solo radar, sin preparar ni enviar |
| `jobhunt status` | Estado del pipeline y mejores oportunidades |
| `jobhunt queue` / `jobhunt queue done 12` | Cola manual / marcar resuelto |
| `jobhunt companies list` | Registro de empresas (activas y propuestas) |
| `jobhunt companies approve "Nombre"` | Aprueba una empresa propuesta (detecta su ATS) |
| `jobhunt stop` / `jobhunt resume` | Interruptor de emergencia: frena todo envío |

(`jobhunt` = `.\.venv\Scripts\python -m jobhunt`.)

## Barandas (siempre activas)

- **Modo sombra por defecto** (`shadow_mode.email` / `shadow_mode.ats` = true). Recorre todo y registra lo que "habría enviado", sin enviar nada. Se apaga por canal: primero email, después ATS.
- **Un solo gate** antes de cada envío. Verifica, en orden:
  1. el archivo STOP;
  2. el puntaje mínimo;
  3. la aprobación del juez;
  4. el tope diario por canal;
  5. un contacto por empresa cada 30 días;
  6. que el destinatario esté verificado.
- **Autorización de trabajo / visa:** se responde con `work_authorization` del perfil solo si se cumplen dos condiciones:
  - el rol es remoto desde Argentina, LATAM, Américas o "anywhere";
  - la pregunta no nombra otro país (por ejemplo "authorized to work in the US" o "the country selected above").

  Si no se cumplen, va a la cola manual.
- **Pasan siempre a la cola manual:**
  - CAPTCHAs visibles: no se resuelven ni se evaden.
  - Preguntas de salario, declaraciones legales y demografía.
  - Campos que el perfil no puede responder.
  - ATS sin adaptador y Easy Apply de LinkedIn.
- **LinkedIn queda 100% manual:** el digest trae los mensajes listos para copiar.
- **El juez LLM revisa cada material**, con un único reintento. Además, un chequeo determinista verifica que todo bullet y skill del CV exista textual en el perfil.

## Cómo se arma el CV

Sigue la guía de [Silver.dev](https://docs.silver.dev/interview-ready/consiguiendo-entrevistas/preparando-el-cv) (cambio [`cv-una-pagina`](openspec/changes/cv-una-pagina/)):

- **Una sola página, siempre.** Se compila, se cuentan las páginas y, si sobra, se recorta lo menos relevante para el aviso (nunca una empresa). Si ni así entra, no se usa: la postulación va a la cola manual con el motivo "el CV no entra en una página" y aparece en el resumen diario.
- **Abre con "Why <empresa> should hire me"**: 2 o 3 oraciones (hasta 60 palabras) que conectan un hecho del perfil con algo que el aviso dice que la empresa busca. El juez rechaza el texto si serviría para otra empresa.
- **Puestos seguidos en una misma empresa van en un solo bloque**, con los cargos anteriores en una línea. En `profile.yaml` siguen separados, porque los formularios los piden así.
- **Topes:** 2 proyectos y 3 certificaciones como máximo, elegidos según el aviso.
- **Texto limpio:** el encabezado lleva solo ciudad y país; las fechas van siempre como "Mar 2025 - Nov 2026"; ninguna raya tipográfica llega al PDF (se convierten a guion simple), y la empresa a la que te postulás nunca aparece como habilidad.
- **Siempre el formato vigente:** cada CV guardado lleva una versión de formato (`FORMAT` en `src/jobhunt/prepare/cv.py`). Un CV de una versión anterior no se envía, no se adjunta y no se ofrece en la página de pendientes; al empezar la preparación se genera de nuevo. Si cambiás las reglas del CV, subí `FORMAT`.
- **Chequeo previo:** antes de preparar se compila un CV mínimo. Si falta Typst o la fuente, la etapa se detiene sin gastar en el LLM y el aviso de fallas dice qué falta.
- **Template:** [`silver-dev-cv`](https://typst.app/universe/package/silver-dev-cv) 1.0.2, compilado con [Typst](https://typst.app). El compilador viene en la dependencia `typst` de Python (se instala con `pip install -e ".[dev]"`, no hay que instalar nada aparte) y el template está copiado en `src/jobhunt/templates/`, así que no se descarga nada al correr. Usa Times New Roman; si la fuente no está instalada, la compilación falla con un error claro en vez de cambiarla por otra.

## Desarrollo

```powershell
.\.venv\Scripts\python -m pytest -q
.\.venv\Scripts\python scripts\record_fixtures.py   # regraba fixtures reales de las fuentes
```
