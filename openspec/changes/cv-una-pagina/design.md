# Design

## Context

Ver `proposal.md` para la motivación. Estado actual:

- `data/profile.yaml` es el CV base: 6 puestos (4 consecutivos en Fortra), 4 proyectos, 21 logros, 6 certificaciones. Es privado y no se versiona.
- `prepare/cv.py` pide al LLM un titular, un resumen y una selección de logros por índice; `build_cv_data` copia los logros textuales y mantiene todos los puestos y todos los proyectos.
- `templates/cv.html.j2` es una plantilla propia que se convierte a PDF con Playwright. Ningún paso mide la longitud.
- El juez solo controla que titular y resumen no inventen hechos. Del lado de la empresa, la etapa de preparación solo dispone del texto del aviso.
- La tarea programada corre en Windows; el desarrollo también ocurre en macOS.

Restricciones: no inventar hechos (requisito vigente "CV adaptado por oportunidad"), títulos de puesto fijos, y ninguna falla puede pasar inadvertida.

## Goals / Non-Goals

**Goals:**
- Garantizar una página con una comprobación sobre el PDF real, no con una estimación.
- Que la selección siga siendo por índices, para conservar el chequeo determinista de hechos.
- Que el recorte sea predecible y se pueda testear sin LLM.

**Non-Goals:**
- Modificar el paquete `silver-dev-cv`: se usa tal cual se publica.
- Regenerar los PDF ya emitidos.
- Buscar datos de la empresa fuera del aviso.

## Decisions

### D1. Template `silver-dev-cv` real, compilado con Typst
El CV se compone con el paquete `silver-dev-cv` 1.0.2 usando sus funciones (`cv`, `section`, `descript`, `job`, `project`, `education`, `oneline-title-item`). Decisión del usuario: seguir el template que recomienda la guía, no una imitación.

- **Compilador**: paquete de Python `typst` (bindings con el compilador incluido; publica instaladores para Windows x64 y macOS). Se declara en `pyproject.toml`, así queda instalado en el entorno del proyecto que usa la tarea programada. No se depende de un binario global.
- **Paquete sin red**: se copia `silver-dev-cv.typ` dentro de `src/jobhunt/templates/` junto con su licencia MIT y se importa por ruta relativa, no con `@preview/...`. Una corrida no descarga nada del registro de Typst.
- **Datos**: Python copia la plantilla y el paquete a una carpeta temporal, escribe ahí los datos del CV en un archivo JSON y la plantilla `cv.typ` los lee con `json()`. El texto nunca se interpola dentro del código Typst, así que no hay que escapar caracteres especiales (`#`, `$`, `*`, `_`, `@`) ni existe riesgo de que un aviso inyecte marcado.
- **Advertencias como errores**: si Typst advierte al compilar (por ejemplo, la fuente no está instalada y la reemplaza por otra), la compilación se considera fallida. El error sigue el camino existente de "no pude preparar los materiales": reintentos, cola manual y reporte.
- **Parámetros fijos**: `lastupdated: "false"` (el pie de "Last updated" viene activado), `continue-header: "false"`, papel carta (`us-letter`, el mismo que hoy; el paquete no fija papel y Typst usa A4 por defecto) y fuente Times New Roman, que es la del paquete por defecto y existe en Windows y macOS.
- **Orden de secciones**, el del ejemplo del paquete: sección inicial, Experience, Skills, Projects, Education. Certificaciones e idiomas van como líneas dentro de Education y Skills.
- **Bloque agrupado**: `job` admite un solo cargo. En un bloque agrupado, `position` lleva el cargo más reciente y la primera línea de la descripción lleva la progresión de cargos con sus años.
- Se elimina `cv.html.j2` y la conversión a PDF con Playwright en `prepare/cv.py`, incluido el respaldo que busca un Chrome instalado.

Alternativa descartada: plantilla HTML que imita el diseño. No agrega dependencias, pero no es el template que pide la guía y obliga a mantener a mano el parecido.

Alternativa descartada: importar `@preview/silver-dev-cv:1.0.2`. Requiere red en la primera compilación de cada máquina y puede fallar en una corrida desatendida.

### D2. Página única: renderizar, contar, recortar
Después de compilar se le pregunta a Typst la cantidad de páginas del documento (consulta sobre el contador de páginas), sin leer el PDF a mano. Con el perfil real y el tamaño de letra del template (11pt), los topes iniciales de D3 no entran en una página: lo habitual es que queden 3 logros en el puesto más reciente, 2 en el bloque agrupado, 9 habilidades y 1 o 2 proyectos con un logro cada uno. Si hay más de una, se aplica el siguiente paso de una escalera fija de recortes y se vuelve a renderizar:

1. Proyectos: un solo logro por proyecto.
2. Puesto más reciente: de 4 logros a 3.
3. Habilidades: de 12 a 9.
4. Bloque agrupado: de 3 logros a 2.
5. Proyectos: de 2 a 1.
6. Certificaciones: de 3 a 1.

Como el LLM devuelve los índices ordenados por relevancia, recortar siempre desde el final quita lo menos relevante. Si se agota la escalera y sigue habiendo más de una página, el veredicto del CV pasa a rechazado con el motivo "no entra en una página" y sigue el camino ya existente hacia la cola manual y el reporte.

Alternativa descartada: estimar líneas por cantidad de caracteres. Falla con cambios de fuente entre Windows y macOS, que es justo donde se rompería sin que nadie lo vea.

Alternativa descartada: achicar la fuente hasta que entre. Produce CVs ilegibles y de tamaño inconsistente.

### D3. Topes iniciales antes de renderizar
`build_cv_data` aplica los topes de partida: 4 logros en el puesto más reciente, 3 en un bloque agrupado, 1 en los puestos restantes, 2 proyectos con hasta 2 logros, 12 habilidades y 3 certificaciones. Así la mayoría de los CV entra en el primer intento y la escalera de D2 queda como red de seguridad.

### D4. Agrupado de puestos como vista, no como dato
Se agrega una función pura que agrupa puestos consecutivos con la misma empresa. Un bloque agrupado tiene el inicio del puesto más antiguo, el fin del más reciente, la lista de cargos en orden cronológico inverso y un conjunto único de logros. Para el LLM, el bloque se presenta como una sola experiencia con todos sus logros numerados, de modo que elige los 3 mejores del conjunto. `profile.yaml` no cambia de estructura y `forms.py` sigue leyendo los puestos individuales.

Alternativa descartada: fusionar los puestos en el perfil. Se perderían las fechas por cargo que piden los formularios.

### D5. Sección "Why <empresa> should hire me"
- El esquema de selección cambia `headline` y `summary` por un único campo `why_hire`. El titular debajo del nombre desaparece.
- El título lo arma la plantilla con el nombre de la empresa del aviso, nunca el LLM. Antes se limpia el nombre: se quitan sufijos societarios (Inc, Corp, LLC, Ltd, S.A.) y se normalizan los nombres escritos todo en mayúsculas.
- El prompt pide 2 o 3 oraciones, permite la primera persona y exige que lo dicho sobre la empresa salga del aviso. Si el aviso no habla de misión ni valores, se apoya en los requisitos del rol.
- Tope de 60 palabras, verificado en código antes de llamar al juez.
- Una sola voz: la sección inicial va en primera persona. El cambio anterior al redactor del CV (reglas aprendidas de los rechazos del juez) pedía un resumen sin ningún pronombre; aquí se conserva su objetivo, no mezclar voces, y sus otras cuatro reglas (una fuente por afirmación, misma fuerza de verbo, mismos hechos, tiempo según las fechas). Un chequeo en código rechaza la tercera persona ("he", "his") en la sección inicial y dispara la reescritura.

### D6. Juez
La rúbrica de `cv` en `judge.py` suma: el texto inicial nombra algo concreto del aviso y no serviría para otra empresa; sin errores de ortografía; logros sin primera persona. El juez ya recibe el aviso como contexto, así que puede contrastar lo que se afirma de la empresa.

Los logros se copian textuales del perfil, así que un logro en primera persona no se arregla reescribiendo: derivaría todos los CV a la cola manual. Por eso el control principal es en el origen: al cargar el perfil se rechaza con un error claro cualquier logro que empiece con "I " o contenga " I " como sujeto, y se corrige el logro existente en `data/profile.yaml`.

### D7. Cambios en el perfil
- `Links` suma `show_github: bool = True`.
- `data/profile.yaml`: se reescribe en tercera persona el logro del cliente automotor de Perú, conservando los mismos hechos y cifras.
- `profile.example.yaml` y `tests/fixtures/profile.yaml` reflejan el campo nuevo.

El resumen y el titular del perfil se conservan: los siguen usando las respuestas de formulario y los emails.

### D8. Formato de los materiales guardados
El JSON del material `cv` cambia de forma (`why_hire` en lugar de `headline` y `summary`, experiencia agrupada). Los materiales anteriores no se migran: el código que los consume solo usa la ruta del PDF.

### D9. Habilidades: separación en el perfil, no filtro en el CV
Una revisión externa del CV marcó procesos ("Proof of Concept", "Technical Discovery") y nombres de empresas en la sección de habilidades. La causa es que el perfil mezclaba todo en `skills` y `stack`, y el CV tomaba de ahí sin distinguir.

- El perfil suma `practices` para procesos, metodologías y funciones. Siguen siendo hechos (juez, emails, formularios), pero el CV arma la sección de habilidades solo con `skills` y `stack`. No hay lista negra de palabras: lo que no está en esas dos listas no puede llegar.
- Validación al cargar el perfil: una habilidad no puede ser una empresa donde se trabajó ni el emisor de una certificación, y un ítem no puede estar a la vez en `practices` y en habilidades.
- Al armar el CV se excluye cualquier habilidad cuyo nombre coincide con la empresa a la que se postula, y el chequeo determinista lo vuelve a verificar.
- El prompt de selección y la rúbrica del juez piden solo tecnologías. Como las habilidades las elige el LLM de la lista permitida, un rechazo del juez sí se corrige en la reescritura.
- Las certificaciones pasan a tener `name` e `issuer`. El CV muestra "Nombre (Emisor)", así el nombre de una empresa nunca encabeza la línea que sigue a las habilidades. Un nombre con el emisor adentro ("Emisor — Nombre") no carga.

Límite conocido: una herramienta que se llama igual que su empresa y no es empleador, emisor ni destinataria (por ejemplo un proveedor de API) no se puede detectar sin una lista. Se resuelve en el dato: en el perfil va el producto ("ElevenLabs API"), y el juez rechaza nombres de empresas sueltos.

Alternativa descartada: filtrar por palabras clave ("discovery", "proof of concept"). Es un parche: no cubre el próximo término.

### D10. Un solo formato de fechas y sin rayas tipográficas
La misma revisión leyó "Mar 2025-– Nov 2026". En el PDF había una sola raya (U+2013); no se pudo reproducir el doble guion con otro extractor, pero la raya es la causa plausible: algunos lectores la convierten mal.

- Todos los rangos salen de una única función y usan guion simple: "Mar 2025 - Nov 2026".
- Todo texto que va al template pasa por una normalización que reemplaza rayas tipográficas por guion simple, venga del perfil, del aviso o del LLM. El perfil no se modifica y el chequeo de hechos compara contra el texto original.
- El encabezado toma solo `location` del perfil. La zona horaria queda en el perfil para los formularios.

### D11. El formato vigente es el único que sale
El CV aprobado por la revisión externa es el resultado de las reglas de este cambio. Quedaban tres caminos por los que podía salir otro:

- **CV ya generados.** Las postulaciones en estado preparado o en la cola manual tenían un PDF del formato anterior. Cada CV guardado lleva ahora una versión de formato (`FORMAT`). Al empezar la preparación, las postulaciones pendientes con un CV de otra versión reciben uno nuevo (solo el CV; respuestas y emails no se rehacen) y conservan su estado. Si el nuevo es rechazado, una postulación preparada pasa a la cola manual.
- **Uso de un CV anterior.** El envío por formulario y por email se bloquea (`blocked:cv_format`) si el CV guardado no es de la versión vigente; la página de pendientes y `queue fill` no lo ofrecen. Es una segunda barrera por si la regeneración no ocurrió (sin LLM, sin presupuesto, error).
- **Entorno sin Typst o sin la fuente.** Antes de preparar se compila un CV mínimo sin LLM. Si falla, la etapa se detiene con un mensaje que dice qué falta y entra al aviso de fallas, en vez de gastar en el LLM aviso por aviso.

Regla para el futuro: todo cambio a las reglas de formato o contenido del CV sube `FORMAT`. Eso solo ya hace que los CV pendientes se regeneren y que los anteriores no se usen.

Alternativa descartada: regenerar los PDF a mano una vez. No cubre el próximo cambio de reglas.

### D12. Logros de proyectos según el aviso
Problema detectado con un aviso de generación de video: el logro que respondía al requisito principal era el segundo de un proyecto. El generador tomaba los dos primeros logros de cada proyecto en el orden del perfil, y el primer paso de la escalera de D2 dejaba uno solo, así que ese logro se perdía.

- La selección trae `project_bullets`: para cada proyecto, los índices de sus logros ordenados por relevancia, igual que `experience_bullets`. `build_cv_data` copia en ese orden; los topes y el recorte quitan desde el final.
- La selección trae `focus` (`experience` o `projects`): qué sección tiene la evidencia principal para el aviso. Con `projects` se usa otra escalera: puesto más reciente a 3, habilidades a 9, bloque agrupado a 2, certificaciones a 1, puesto más reciente a 2, un logro por empresa anterior, y recién entonces un logro en el proyecto menos relevante, un logro por proyecto y un solo proyecto. Un foco desconocido o ausente usa la escalera de D2.
- `selection_problems` comprueba sin LLM que la selección ordena los logros de cada proyecto que se muestra y que trae el foco. Si falta, se pide una vez más; si sigue faltando, el CV se rechaza y va a la cola manual, en vez de caer en silencio al orden del perfil.
- Sube `FORMAT` a 3: los CV pendientes se regeneran con la regla nueva (D11).

Qué sigue dependiendo del LLM: cuál logro es el más relevante y cuál es el foco. El código garantiza que la elección exista y que se respete.

### D13. CV para un rol técnico
Problema detectado en el screening de Mindtech (Sr AI Engineer, Video Generation): el recruiter dijo que el CV no lo convencía para un rol técnico. El trabajo actual (Postty) aparecía como proyecto, la sección Skills no mostraba frameworks, librerías ni modelos de video (un técnico busca con Ctrl+F) y DevRev mostraba un solo logro.

- El perfil acepta `skill_groups`: grupos con nombre ("Video generation", "Engineering & cloud"...). Sus elementos son habilidades permitidas, con las mismas reglas que `skills` y `stack` (ni empresas, ni emisores, ni prácticas). El CV muestra una línea por grupo, con los grupos en el orden de su habilidad más relevante; lo elegido que no está en ningún grupo va en "Other". Sin grupos, una sola línea "Skills" como antes.
- Con grupos el tope de habilidades sube a 24; el recorte de habilidades quita la cuarta parte (12 a 9, 24 a 18).
- Un puesto actual o que terminó hace 12 meses o menos muestra hasta 3 logros aunque no sea el más reciente; el más reciente muestra hasta 5. La escalera de D2 baja el más reciente de 5 a 4 antes de llevarlo a 3, y como último recurso deja un logro por empresa anterior.
- Un puesto puede tener `url`; el CV la muestra al lado de la empresa, como en los proyectos.
- Nuevo foco `current_role` para cuando la evidencia principal es el puesto actual: pierden contenido primero los proyectos, las certificaciones y los puestos viejos (a un logro), después se quitan certificaciones y proyectos, luego las habilidades; un puesto anterior que terminó hace 12 meses o menos sigue la historia técnica del actual y pierde logros recién al final, junto con el puesto actual. Pedido del recruiter de Mindtech: DevRev con un solo logro se leía como "PM de AI".
- Lo mismo con el foco `experience` (la escalera por defecto): un puesto anterior reciente conserva sus logros hasta que se quitaron los proyectos y las certificaciones, y los puestos viejos bajan a 2 y a 1 como antes. Visto en el CV para Mercado Libre: la escalera dejaba un proyecto y una certificación y bajaba DevRev, el puesto que más probaba el aviso, a un logro.
- La escalera recorta en orden y para en el primer paso que entra, y ese paso puede liberar varias líneas (quitar un proyecto, bajar todos los puestos a un logro). Después de entrar, se prueba deshacer cada recorte anterior, del último aplicado (lo más importante) al primero, y se conserva cada uno que sigue entrando en una página. Cuesta hasta una compilación por paso; un recorte que otro posterior ya cubre no se compila.
- El redactor no pone seguidos dos logros del mismo puesto que digan lo mismo. El juez no lo rechaza: en un bloque agrupado los puestos repiten tareas (Fortra tiene cuatro con logros parecidos) y un rechazo deja al aviso sin CV. Probado con el aviso de Mindtech: sin quitar los proyectos antes, el puesto actual perdía el logro de AWS, un requisito obligatorio.
- El redactor pone primero los logros que prueban los requisitos obligatorios del aviso, porque el recorte quita desde el final.
- La regla del redactor para roles de ingeniería: primero lo que el candidato diseñó, construyó, integró o desplegó, y en Skills primero lo que el aviso nombra o un técnico buscaría.
- Sube `FORMAT` a 4.

Qué cambió en el perfil, no en el código: Postty pasó de proyecto a puesto actual, con logros verificados contra su repositorio.

## Risks / Trade-offs

- [La fuente no está instalada y Typst usa otra sin avisar, cambiando el corte de página] → la comprobación de D2 corre en la misma máquina que genera el PDF; una fuente faltante es un error de compilación (D1), no un reemplazo silencioso.
- [El paquete tiene detalles sin pulir: opciones booleanas como texto, pie de fecha, enlaces vacíos] → parámetros fijados en D1, nunca se pasa un enlace vacío, y un test compila un CV completo.
- [Una versión futura del compilador rompe el paquete, que no declara versión mínima] → se fija la versión de `typst` en `pyproject.toml` y la copia local del paquete no cambia sola.
- [La dependencia no está instalada en el entorno de la tarea programada] → falla al compilar, el CV queda rechazado y va a la cola manual y al reporte; la migración incluye instalarla y probarla con una tarea programada temporal.
- [El recorte deja un CV demasiado corto en avisos poco afines] → los topes de D3 son máximos y la escalera solo actúa si hay desborde.
- [El texto inicial queda forzado en avisos de intermediarios] → escenario propio en la spec; el juez rechaza lo genérico.
- [Un bloque agrupado oculta en qué cargo ocurrió cada logro] → aceptado; los cargos y fechas individuales siguen en el perfil y en los formularios.
- [La validación de primera persona rechaza un perfil que hoy carga] → el mensaje indica el logro exacto; se corrige en la misma tarea que agrega la validación.
- [El juez no es un corrector ortográfico exhaustivo] → reduce los errores pero no reemplaza una revisión humana del perfil base.

## Migration Plan

1. Corregir `data/profile.yaml` antes de activar la validación de primera persona.
2. Instalar la dependencia `typst` en el entorno del proyecto en la PC con Windows y comprobar, con una tarea programada temporal, que compila un CV.
3. Desplegar el código y generar un CV de muestra con un aviso real; revisar el PDF a mano.
4. Rollback: revertir el commit. Los PDF ya generados no se tocan.

## Open Questions

- Si el perfil público de GitHub tiene actividad suficiente para mostrarlo. No cambia el diseño: se resuelve con `show_github` en el perfil.
