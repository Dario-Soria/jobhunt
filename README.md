# jobhunt — agente local de búsqueda de trabajo

Corre en tu PC (Windows) una vez por día, a las 09:00, y hace esto:
1. Recolecta avisos de fuentes gratuitas, Indeed y la búsqueda pública de LinkedIn incluidos (solo califica los publicados en las últimas 36 hs: si un día no corre, al siguiente no se pierde nada).
2. Filtra los que sirven para alguien remoto desde Buenos Aires.
3. Los puntúa contra tu perfil. Los que quedan cerca del umbral, por arriba o por abajo, se deciden con un modelo mejor.
4. Prepara CV adaptado, respuestas a las preguntas reales del formulario, email y mensajes de LinkedIn (no gasta en avisos de más de 14 días).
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

En macOS corre igual, lanzado a mano (las tareas programadas y el acceso directo del escritorio son solo de Windows). El entorno va en otra carpeta para no pisar el de Windows:

```bash
python3 -m venv .venv-mac
.venv-mac/bin/python -m pip install -e ".[dev]"
PLAYWRIGHT_BROWSERS_PATH=.playwright-browsers .venv-mac/bin/python -m playwright install chromium
```

Los comandos son los mismos, con `.venv-mac/bin/jobhunt` en lugar de `.\.venv\Scripts\python -m jobhunt`. La clave de Claude y la de Gmail quedan en el Llavero de macOS. No corras el agente en dos computadoras con copias distintas de `data/`: cada copia ignora lo que envió la otra y podés postular dos veces a la misma empresa.

### 1. Perfil (`data/profile.yaml`)

Es la **única fuente de hechos**: el agente nunca escribe nada que no esté acá. Partí de `profile.example.yaml`. Después validalo:

```powershell
.\.venv\Scripts\python -m jobhunt profile
```

- Para actualizarlo, editá el YAML: experiencia, bullets, proyectos y `standard_answers`.
- Los bullets van sin primera persona ("Built…", no "I built…"): se copian textuales al CV, y el perfil no carga si alguno usa "I".
- `links.show_github: false` oculta el link a GitHub en el CV.
- `skills` y `stack` son lo único que sale en la sección Skills del CV: solo tecnologías, herramientas, lenguajes, plataformas y dominios técnicos. Los procesos y formas de trabajo ("Proof of Concept", "Pre-Sales Engineering") van en `practices`: el agente los usa como hechos, pero no los lista como habilidad. Una empresa donde trabajaste no puede ir como habilidad; el perfil no carga.
- `skill_groups` agrupa la sección Skills del CV ("Video generation": [...], "Engineering & cloud": [...]): una línea por grupo. Sus elementos siguen las mismas reglas que `skills` y `stack`.
- Un puesto puede llevar `url` (sitio de la empresa o del producto): el CV lo muestra al lado del nombre.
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

Todos los días a las 13:00 te llega un mail con cada corrida del día, la de las 09:00 (bien, con errores, falló o no corrió), lo que hizo el agente y lo que quedó pendiente. Si una corrida falla, además llega un aviso en el momento (uno por día).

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

Registra la tarea "jobhunt" a las 09:00 (una corrida por día) y la tarea "jobhunt-report" (resumen diario) a las 13:00, con "ejecutar en cuanto sea posible". Después del resumen no corre nada más hasta el día siguiente: si la PC estaba apagada y una corrida programada arranca pasadas las 13:00, se omite. Para quitarlas: `jobhunt schedule --remove`.

Los navegadores de Playwright se instalan dentro del proyecto, porque la tarea programada no siempre ve los de `%LOCALAPPDATA%`:

```powershell
$env:PLAYWRIGHT_BROWSERS_PATH = ".playwright-browsers"; .\.venv\Scripts\python -m playwright install chromium
```

### 7. Indeed (no hace falta configurar nada)

Indeed viene prendido (`sources.indeed: true`). Se lee con [JobSpy](https://github.com/speedyapply/JobSpy), que usa la misma API que la app móvil de Indeed: **no pide cuenta ni login**. Por defecto busca cada término de `search_queries`, de las últimas 24 hs, en dos lugares:

- **Indeed Argentina:** los avisos remotos ("Desde casa") y los presenciales o híbridos de CABA y provincia de Buenos Aires.
- **Indeed México, solo remotos:** muchos piden vivir en México, así que Claude lee cada uno y decide si acepta gente desde Argentina.
 Para sumar otro país o cambiar eso, mirá el bloque `indeed:` de `config.example.yaml`.

- **No es oficial.** Indeed cerró su API pública de búsqueda. Si Indeed cambia la suya o bloquea las consultas, la fuente falla y el error aparece en el resumen diario por mail ("Fuente con error: indeed"). Suele arreglarse actualizando JobSpy.
- **Cómo se postula.** Si el aviso manda al sitio de la empresa, el agente lo trata como cualquier otro: si es Greenhouse, Lever o Ashby, lo llena solo. Si se postula dentro de Indeed ("Postularse con Indeed"), primero busca el mismo aviso en el portal de la empresa. Si no lo encuentra, va a la cola manual con el CV y las respuestas listos, para que lo mandes vos con tu cuenta de Indeed. El agente nunca inicia sesión en Indeed.

### 8. LinkedIn (no hace falta configurar nada)

LinkedIn viene prendido (`sources.linkedin: true`). El agente lee la **búsqueda pública de empleos**, la que se ve sin iniciar sesión, también con [JobSpy](https://github.com/speedyapply/JobSpy). **No usa tu cuenta, tu sesión ni tus cookies**, y no hay que darle ninguna credencial.

- **Qué busca.** Cada término de `linkedin.queries` en Argentina, de las últimas 48 hs. La búsqueda de LinkedIn trae de todo, así que solo se guardan los avisos cuyo título es de rol objetivo o adyacente.
- **Tope por corrida.** LinkedIn frena a los pocos pedidos seguidos. Por eso hay un máximo de búsquedas por corrida (`linkedin.max_queries_per_run`, 12). Si configurás más términos, se van rotando entre corridas.
- **No es oficial.** Si LinkedIn limita el ritmo, el agente deja de pedirle en esa corrida, se queda con lo que ya trajo y el aviso sale en el resumen diario. Si directamente no responde, la fuente queda con error ("Fuente con error: linkedin"). Para apagarla: `sources.linkedin: false`.
- **Cómo se postula.** El agente busca el mismo aviso en el portal de la empresa (Greenhouse, Lever o Ashby) y, si está, lo llena ahí. Si no, va a la cola manual con el CV y las respuestas listos. Easy Apply, mensajes e invitaciones siguen siendo siempre manuales: el agente nunca entra a LinkedIn con tu cuenta.

### 9. Qué empresas lee y qué avisos deja pasar

- **Registro de empresas.** `companies.yaml` es la lista de portales (Greenhouse, Lever, Ashby) que el agente lee en cada corrida. Incluye empresas que contratan en Argentina o LATAM.
- **Empresas que entran solas.** Si un aviso elegible aparece en otra fuente (LinkedIn, Get on Board, un agregador) y el mismo aviso está en el portal de la empresa, la empresa queda activa sin que la apruebes. El alta aparece en el resumen diario ("Empresas que sumé al registro") y vive en la base, no en `companies.yaml`. Si hay un portal con ese nombre pero sin el aviso, la empresa queda solo propuesta.
- **Intermediarias.** Silver.dev, Hire Hangar, Truelogic, Coderio y Anyone AI publican puestos de otras empresas y los dejan abiertos durante meses. A esas no se les aplica ningún corte por antigüedad (`limits.no_age_limit_companies`): mientras el aviso esté en su portal, se califica.
- **Primera lectura.** Durante los tres días siguientes al alta de una empresa, sus avisos se califican aunque tengan hasta 14 días (`limits.new_company_backlog_days`), no solo 36 hs.
- **Títulos.** Cuatro familias: preventa, posventa y entrega, constructor de IA, y automatización e integraciones. Las listas están en `src/jobhunt/qualify/rules.py`.
- **Idioma.** Los avisos escritos en portugués o que exigen portugués se descartan.
- **Ubicación.** Remoto para Argentina, o presencial/híbrido solo en CABA y provincia de Buenos Aires. Presencial o híbrido en otra provincia se descarta.

## Uso diario

| Comando | Qué hace |
|---|---|
| `jobhunt run` | Corrida completa (es lo que corre la tarea programada) |
| `jobhunt run --stages collect,qualify,digest` | Solo radar, sin preparar ni enviar |
| `jobhunt status` | Estado del pipeline y mejores oportunidades |
| `jobhunt queue` / `jobhunt queue done 12` | Cola manual / marcar resuelto |
| `jobhunt companies list` | Registro de empresas (activas y propuestas; `active*` = entró sola) |
| `jobhunt companies approve "Nombre"` | Aprueba una empresa propuesta (detecta su ATS) |
| `jobhunt companies reject "Nombre"` | Saca una empresa del registro (también una que entró sola) |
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
  - ATS sin adaptador, Easy Apply de LinkedIn y "Postularse con Indeed".
- **LinkedIn queda 100% manual:** el digest trae los mensajes listos para copiar.
- **El juez LLM revisa cada material**, con un único reintento. Además, un chequeo determinista verifica que todo bullet y skill del CV exista textual en el perfil.

## Cómo se arma el CV

Sigue la guía de [Silver.dev](https://docs.silver.dev/interview-ready/consiguiendo-entrevistas/preparando-el-cv) (cambio [`cv-una-pagina`](openspec/changes/cv-una-pagina/)):

- **Una sola página, siempre.** Se compila, se cuentan las páginas y, si sobra, se recorta lo menos relevante para el aviso (nunca una empresa). Si ni así entra, no se usa: la postulación va a la cola manual con el motivo "el CV no entra en una página" y aparece en el resumen diario. Después de recortar, vuelve a poner lo recortado que todavía entra, empezando por lo más importante, para que no quede lugar libre al pie.
- **Abre con "Why <empresa> should hire me"**: 2 o 3 oraciones (hasta 60 palabras) que conectan un hecho del perfil con algo que el aviso dice que la empresa busca. El juez rechaza el texto si serviría para otra empresa.
- **Puestos seguidos en una misma empresa van en un solo bloque**, con los cargos anteriores en una línea. En `profile.yaml` siguen separados, porque los formularios los piden así.
- **Topes:** 2 proyectos y 3 certificaciones como máximo, elegidos según el aviso.
- **Texto limpio:** el encabezado lleva solo ciudad y país; las fechas van siempre como "Mar 2025 - Nov 2026"; ninguna raya tipográfica llega al PDF (se convierten a guion simple), y la empresa a la que te postulás nunca aparece como habilidad.
- **Logros de proyectos según el aviso:** para cada proyecto el CV muestra los logros más relevantes para ese aviso, no los primeros del perfil. Si lo que pide el aviso se demuestra sobre todo con los proyectos, el recorte a una página saca primero contenido de la experiencia. Si la selección no trae ese orden, el CV no se usa y la postulación va a la cola manual.
- **Para roles técnicos:** el puesto actual va arriba como experiencia (con su `url`) y muestra hasta 5 logros; un puesto anterior que terminó hace 12 meses o menos, hasta 3, y pierde logros recién después de los proyectos. Si el perfil tiene `skill_groups`, Skills sale en una línea por grupo (modelos, frameworks, nube...) con hasta 24 habilidades, porque quien lo lee busca palabras clave. Si lo que pide el aviso se demuestra sobre todo con el puesto actual, el recorte saca primero proyectos, certificaciones, puestos anteriores y habilidades.
- **Siempre el formato vigente:** cada CV guardado lleva una versión de formato (`FORMAT` en `src/jobhunt/prepare/cv.py`). Un CV de una versión anterior no se envía, no se adjunta y no se ofrece en la página de pendientes; al empezar la preparación se genera de nuevo. Si cambiás las reglas del CV, subí `FORMAT`.
- **Chequeo previo:** antes de preparar se compila un CV mínimo. Si falta Typst o la fuente, la etapa se detiene sin gastar en el LLM y el aviso de fallas dice qué falta.
- **Template:** [`silver-dev-cv`](https://typst.app/universe/package/silver-dev-cv) 1.0.2, compilado con [Typst](https://typst.app). El compilador viene en la dependencia `typst` de Python (se instala con `pip install -e ".[dev]"`, no hay que instalar nada aparte) y el template está copiado en `src/jobhunt/templates/`, así que no se descarga nada al correr. Usa Times New Roman; si la fuente no está instalada, la compilación falla con un error claro en vez de cambiarla por otra.

## Desarrollo

```powershell
.\.venv\Scripts\python -m pytest -q
.\.venv\Scripts\python scripts\record_fixtures.py   # regraba fixtures reales de las fuentes
```
