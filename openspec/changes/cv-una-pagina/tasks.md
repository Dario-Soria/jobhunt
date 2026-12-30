# Tasks

## 1. CV base y perfil

- [x] 1.1 Reescribir en tercera persona el logro en primera persona de `data/profile.yaml`, con los mismos hechos y cifras; verificar que ningún logro del perfil contiene "I " como sujeto
- [x] 1.2 Agregar `show_github` (por defecto activado) a `Links` en `src/jobhunt/profile.py`, `profile.example.yaml` y `tests/fixtures/profile.yaml`; verificar con un test en `tests/test_profile.py` que el valor por defecto y el desactivado se cargan bien
- [x] 1.3 Rechazar al cargar el perfil los logros redactados en primera persona, con un mensaje que cite el logro; verificar con tests de un perfil válido y uno inválido, y que `data/profile.yaml` carga sin error

## 2. Agrupado de puestos y topes de contenido

- [x] 2.1 Agregar la función que agrupa puestos consecutivos de una misma empresa (rango de fechas, cargos, logros unificados); verificar con tests de cuatro puestos consecutivos, puestos alternados y un solo puesto
- [x] 2.2 Presentar al LLM cada bloque agrupado como una sola experiencia con sus logros numerados y mapear los índices de vuelta a los logros del perfil; verificar con un test que la selección devuelve logros textuales del perfil
- [x] 2.3 Aplicar en `build_cv_data` los topes iniciales (4 logros en el puesto más reciente, 3 en bloque agrupado, 1 en el resto, 2 proyectos con hasta 2 logros, 12 habilidades, 3 certificaciones); verificar con tests que cada tope se respeta y que todas las empresas siguen presentes
- [x] 2.4 Actualizar `unsupported_cv_facts` para la experiencia agrupada y las certificaciones; verificar con un test que un logro, cargo o certificación ajenos al perfil se reportan

## 3. Sección "Why <empresa> should hire me"

- [x] 3.1 Cambiar el esquema y el prompt de selección: `why_hire` reemplaza a `headline` y `summary`, 2 o 3 oraciones, lo dicho sobre la empresa sale del aviso; actualizar `tests/test_prompts.py` y verificar que pasa
- [x] 3.2 Agregar la limpieza del nombre de la empresa para el título (sufijos societarios, nombres en mayúsculas); verificar con tests de "OMNIX AI Corp", "THE CLEARPOINT AI" y un nombre sin cambios
- [x] 3.3 Verificar en código el tope de 60 palabras de `why_hire` y pedir una reescritura si se excede; verificar con un test

## 4. Template silver-dev-cv con Typst

- [x] 4.1 Agregar `typst` con versión fijada a `pyproject.toml` y verificar en un entorno limpio que `import typst` funciona y compila un documento a PDF (la instalación en el entorno de Windows se verifica en 7.2)
- [x] 4.2 Copiar `silver-dev-cv.typ` 1.0.2 y su licencia MIT a `src/jobhunt/templates/`, incluirlos en los archivos empaquetados de `pyproject.toml` y verificar que el ejemplo del paquete compila importándolo por ruta relativa, sin red
- [x] 4.3 Escribir la plantilla `cv.typ` que lee los datos desde JSON y usa las funciones del paquete, con papel carta, pie de fecha apagado y el orden de secciones de la spec; verificar con un test que compila un CV del perfil de prueba y que el texto del PDF abre con "Why <empresa> should hire me" seguido de Experience
- [x] 4.4 Representar el bloque agrupado con el cargo más reciente en el encabezado y la progresión de cargos en la primera línea; verificar en el texto del PDF que aparecen los cuatro cargos y el rango total de fechas
- [x] 4.5 Verificar con un test que un perfil con caracteres especiales de Typst (`#`, `$`, `*`, `_`, `@`) compila y que esos caracteres salen literales en el PDF
- [x] 4.6 Mostrar el link a GitHub solo si `show_github` está activado y hay dirección, sin pasar nunca un enlace vacío al paquete; verificar con tests de ambos casos
- [x] 4.7 Tratar como error de compilación cualquier advertencia de Typst (por ejemplo, una fuente no instalada); verificar con un test que una fuente inexistente falla, y que en macOS el PDF incrusta Times New Roman (en Windows se verifica en 7.2)
- [x] 4.8 Reemplazar `render_html` y `render_pdf` en `src/jobhunt/prepare/cv.py` por la compilación con Typst, eliminar `cv.html.j2` y actualizar `tests/test_prepare.py`; verificar que no quedan referencias a la plantilla HTML del CV

## 5. Control de una página

- [x] 5.1 Agregar el conteo de páginas consultando a Typst el documento compilado; verificar con un test sobre un documento de una página y otro de dos
- [x] 5.2 Implementar la escalera de recortes del diseño (D2) como función pura sobre los datos del CV; verificar con tests que cada paso quita lo esperado y nunca elimina una empresa
- [x] 5.3 Integrar en `prepare/pipeline.py` el ciclo renderizar, contar y recortar; si se agota la escalera, marcar el CV como rechazado con el motivo "no entra en una página" y encolarlo en la cola manual; verificar con un test que simula un desborde persistente y comprueba la entrada en la cola manual
- [x] 5.4 Verificar que el rechazo por longitud aparece en el reporte diario, con un test en `tests/test_report.py`

## 6. Juez

- [x] 6.1 Ampliar la rúbrica de `cv` en `src/jobhunt/prepare/judge.py`: texto inicial específico del aviso, sin errores de ortografía, logros sin primera persona, primera persona permitida en la sección inicial; actualizar `tests/test_prompts.py` y verificar que pasa
- [x] 6.2 Pasar al juez el texto completo del CV (sección inicial, habilidades y logros); verificar con un test que el texto revisado incluye la sección inicial y los logros

## 7. Verificación integrada

- [x] 7.1 Ejecutar toda la suite con `pytest` y verificar que pasa
- [ ] 7.2 En la PC con Windows, instalar la dependencia con `pip install -e ".[dev]"` en `.venv`, compilar un CV desde una tarea programada temporal y verificar que el PDF se genera con Times New Roman; eliminar la tarea temporal al terminar
- [ ] 7.3 Generar un CV real para un aviso de la base con el perfil privado y verificar que el PDF tiene una página, abre con "Why <empresa> should hire me" y muestra Fortra como un solo bloque
- [ ] 7.4 Generar un CV para un aviso de un intermediario y verificar que el texto inicial se centra en el rol
- [x] 7.5 Actualizar la sección de CV de `README.md` y verificar que describe la página única, la sección inicial y la dependencia de Typst

## 8. Correcciones tras la revisión externa del CV

- [x] 8.1 Agregar `practices` al perfil y armar la sección de habilidades solo con `skills` y `stack`; mover los procesos en `data/profile.yaml`, `profile.example.yaml` y el perfil de prueba; verificar con tests que un proceso no llega al CV aunque la selección lo pida y que sigue figurando entre los hechos
- [x] 8.2 Rechazar al cargar el perfil una habilidad que es un empleador o un emisor de certificación, y un ítem repetido entre `practices` y habilidades; verificar con tests que el error nombra el ítem
- [x] 8.3 Excluir de las habilidades el nombre de la empresa a la que se postula y sumarlo al chequeo determinista; verificar con tests de variantes del nombre
- [x] 8.4 Pedir solo tecnologías en el prompt de selección y en la rúbrica del juez; verificar en `tests/test_prompts.py`
- [x] 8.5 Estructurar las certificaciones con `name` e `issuer`, mostrarlas como "Nombre (Emisor)" y rechazar el emisor dentro del nombre; convertir las de `data/profile.yaml`; verificar con tests
- [x] 8.6 Generar todos los rangos de fechas con una única función y guion simple, y normalizar las rayas tipográficas de todo texto que va al template; verificar con un test que el PDF no contiene ninguna raya aunque el perfil las tenga
- [x] 8.7 Mostrar en el encabezado solo ciudad y país; verificar con un test que el PDF no contiene la zona horaria
- [x] 8.8 Documentar en `README.md` la diferencia entre habilidades y procesos y el formato de certificaciones

## 9. Que el formato vigente sea el único que sale

- [x] 9.1 Guardar la versión de formato en cada CV y agregar la comprobación de vigencia; verificar con un test que un CV anterior, vacío o ilegible no cuenta como vigente
- [x] 9.2 Regenerar al inicio de la preparación el CV de las postulaciones preparadas o en cola manual que tengan uno anterior, sin cambiarles el estado; verificar con un test que quedan con un CV vigente y que una segunda corrida no vuelve a llamar al LLM
- [x] 9.3 Bloquear el envío por formulario y por email, la página de pendientes y `queue fill` cuando el CV no es vigente; verificar con un test que el CV anterior no se sube, no se adjunta ni se ofrece
- [x] 9.4 Compilar un CV mínimo antes de preparar y detener la etapa sin usar el LLM si falla; verificar con tests que no hay llamadas al LLM y que el error aparece entre los errores de la corrida
- [x] 9.5 Documentar en `README.md` la regeneración y la regla de subir la versión de formato

## 10. Logros de proyectos según el aviso

- [x] 10.1 Agregar a la selección el orden de los logros de cada proyecto y usarlo al armar el CV; verificar con un test que el logro más relevante queda primero y sobrevive al recorte
- [x] 10.2 Agregar el foco del CV y la escalera que recorta la experiencia antes que los proyectos; verificar con un test cada paso y que un foco desconocido usa la escalera habitual
- [x] 10.3 Comprobar sin LLM que la selección ordena los logros de los proyectos mostrados, pedirla de nuevo una vez y rechazar el CV si sigue incompleta; verificar con tests el reintento y la derivación a la cola manual
- [x] 10.4 Subir la versión de formato a 3 y documentar en `README.md` la selección de logros de proyectos

## 11. CV para un rol técnico

- [x] 11.1 Aceptar `skill_groups` en el perfil con las mismas reglas que `skills` y mostrar una línea por grupo en el CV; verificar con tests el orden de los grupos, la línea "Other" y el tope de 24
- [x] 11.2 Mostrar hasta 3 logros de un puesto anterior reciente y hasta 5 del más reciente, con la escalera ajustada; verificar con tests cada paso
- [x] 11.3 Agregar `url` al puesto y mostrarla al lado de la empresa; verificar con un test sobre el PDF
- [x] 11.4 Agregar el foco `current_role` y su escalera; verificar con un test cada paso
- [x] 11.5 Agregar al redactor la regla para roles de ingeniería; verificar con un test del prompt
- [x] 11.6 Subir la versión de formato a 4 y documentar en `README.md` y `profile.example.yaml`
- [x] 11.7 Con los focos `experience` y `current_role`, que un puesto anterior reciente pierda logros recién sin proyectos ni certificaciones; verificar con tests cada escalera
- [x] 11.8 Después del primer paso que entra, devolver lo recortado que sigue entrando, del recorte más importante al menos importante; verificar con un test de página de juguete
- [x] 11.9 Prohibirle al redactor dos logros seguidos del mismo puesto que digan lo mismo y a la sección inicial que el puesto actúe; verificar con tests de los prompts
- [x] 11.10 Subir la versión de formato a 5 para que los CV pendientes se regeneren con estas reglas

## Workflow follow-up

- Archivar el cambio cuando el CV de muestra esté revisado.
- Tener en cuenta que `application-preparation` la crea el cambio `job-hunt-agent`, todavía sin archivar.
