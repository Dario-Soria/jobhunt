# Tasks

## 1. Base del proyecto

- [x] 1.1 Crear estructura del proyecto Python (paquete, `data/` y `.env` en `.gitignore`, config YAML con modo sombra activo por defecto) y verificar que `python -m <paquete> --help` corre
- [x] 1.2 Agregar dependencias (Playwright + Chromium, cliente de Anthropic, cliente de Gmail API, keyring, pytest) y verificar que se instalan y que `playwright install chromium` termina bien
- [x] 1.3 Crear el esquema SQLite (empresas, oportunidades, fuentes, puntajes, contactos, materiales, envíos, eventos, costos LLM) con migración inicial y verificarlo con un test que crea la base vacía
- [x] 1.4 Implementar el lock de corrida y el registro de transiciones de estado, y verificar con tests de corrida solapada y de historial de estados (spec pipeline-tracking)

## 2. Perfil del candidato

- [x] 2.1 Definir el esquema de `profile.yaml` y transcribir el CV y el perfil de LinkedIn actuales; verificar con un test que valida el perfil y falla si faltan campos obligatorios
- [x] 2.2 Implementar la importación de `Connections.csv` del export oficial de LinkedIn y verificar con un CSV de ejemplo que se cargan nombre, empresa, cargo y fecha
- [x] 2.3 Implementar la clasificación de campos sensibles (salario, visa/autorización, declaraciones legales, demografía) y verificar con tests de preguntas reales de Greenhouse, Lever y Ashby
- [x] 2.4 Documentar en `README.md` cómo actualizar el perfil y cómo exportar las conexiones desde LinkedIn, y verificar siguiendo los pasos

## 3. Recolección de avisos

- [x] 3.1 Definir la interfaz de adaptador de fuente, el modelo normalizado y la deduplicación; verificar con tests del mismo aviso en dos fuentes y del aviso repetido entre corridas
- [x] 3.2 Crear `companies.yaml` con la primera lista curada de los segmentos 1–3 (verificando ATS y slug de cada empresa) y verificar que cada entrada responde en su API pública
- [x] 3.3 Implementar adaptadores de Greenhouse, Lever y Ashby con rate limit y verificar con fixtures JSON grabados
- [x] 3.4 Implementar el adaptador de HN "Who is hiring?" (API de Algolia, parseo de "Empresa | Rol | REMOTE", extracción de emails) y verificar con fixtures del hilo de noviembre 2026
- [x] 3.5 Implementar adaptadores de YC Jobs, Get on Board, Himalayas, RemoteOK, We Work Remotely, aijobs.net y boards Getro, y verificar cada uno con fixtures grabados
- [x] 3.6 Implementar la detección de avisos cerrados (ausente dos corridas seguidas) y el aislamiento de fallos por fuente, y verificar con tests de fuente caída y de aviso retirado
- [x] 3.7 Implementar la propuesta de empresas nuevas vistas en HN/YC para el registro y verificar que no se agregan sin aprobación

## 4. Calificación

- [x] 4.1 Implementar el filtro por reglas (ubicación, rol, seniority, "requiere título") y verificar con una tabla de casos reales (US only, LATAM, Argentina, junior, adyacente)
- [x] 4.2 Integrar el cliente de LLM con registro de costo por llamada y tope diario (fijando IDs de modelo vigentes según la referencia de la API) y verificar con un test que corta al superar el tope
- [ ] 4.3 Implementar la clasificación de elegibilidad ambigua y el scoring 0–100 con salida estructurada, y verificar sobre un set de 20 avisos etiquetados a mano que el acuerdo es aceptable
- [x] 4.4 Implementar la asignación de segmento y la priorización, y verificar con tests de un aviso por segmento

## 5. Digest y programación (hito: radar funcionando)

- [ ] 5.1 Implementar la autenticación OAuth de Gmail con credenciales en keyring y verificar enviando un email de prueba a la propia cuenta
- [ ] 5.2 Implementar el digest HTML (métricas, oportunidades calificadas, fuentes con error, empresas propuestas) y verificar con un snapshot test y un envío real a la propia cuenta
- [x] 5.3 Crear el script de registro de la tarea programada de Windows (hoy 08:00 y 12:00, "ejecutar en cuanto sea posible") y verificar con `schtasks /Query` y una corrida disparada a mano
- [ ] 5.4 Correr el radar una semana y ajustar filtros y umbral de puntaje con los resultados; verificar que el digest diario llega y que los descartes tienen sentido

## 6. Contactos

- [x] 6.1 Implementar el cruce de conexiones por empresa (normalización de nombres de empresa) y verificar con conexiones de ejemplo de DevRev y Fortra
- [x] 6.2 Implementar la búsqueda de quien contrata (emails de HN, páginas de equipo, organización de GitHub) y verificar con fixtures HTML de 3 empresas
- [x] 6.3 Implementar la deducción por patrón y la verificación de email (MX/SMTP, catch-all → no verificado) y verificar con tests de los tres estados

## 7. Preparación de materiales

- [x] 7.1 Implementar la generación del CV adaptado (selección de hechos del perfil → HTML → PDF) y verificar que el PDF se genera y que todo dato fáctico existe en el perfil
- [ ] 7.2 Implementar la redacción de respuestas de formulario, email y borradores de LinkedIn, y verificar con snapshots sobre 3 oportunidades reales
- [x] 7.3 Implementar el juez con rúbrica, reescritura única y derivación a cola manual, y verificar con un borrador que contiene una afirmación inventada

## 8. Envío en modo sombra

- [x] 8.1 Implementar el gate de envío (STOP, modo sombra, umbral, topes, un contacto por empresa cada 30 días, destinatario verificado, juez) y verificar con un test por cada baranda
- [x] 8.2 Implementar adaptadores de formulario para Greenhouse, Lever y Ashby con detección de CAPTCHA, campos sensibles y desconocidos, y verificar contra páginas HTML grabadas sin enviar
- [x] 8.3 Implementar la confirmación post-envío y el estado "incierto", y verificar con fixtures de páginas de confirmación y de error
- [x] 8.4 Implementar el envío de email por Gmail API con guardado de hilo, y verificar en modo sombra que se registra el payload completo sin enviar
- [x] 8.5 Agregar al digest las secciones "habría enviado", cola manual y borradores de LinkedIn, y verificar con un snapshot test
- [ ] 8.6 Correr una semana en modo sombra y revisar a diario los "habría enviado"; verificar que al menos 10 envíos simulados se aprueban sin cambios antes de activar

## 9. Seguimiento y respuestas

- [ ] 9.1 Implementar la detección de respuestas en los hilos de Gmail y verificar con un hilo de prueba respondido desde otra cuenta
- [x] 9.2 Implementar el seguimiento único a los 6 días hábiles con cancelación por respuesta o aviso cerrado, y verificar con tests de fechas

## 10. Activación e integración

- [ ] 10.1 Desactivar el modo sombra para email, ejecutar una corrida real y verificar en Gmail y en el digest que los envíos coinciden
- [ ] 10.2 Desactivar el modo sombra para ATS, ejecutar una corrida real y verificar las confirmaciones y capturas de cada postulación
- [ ] 10.3 Probar el interruptor de emergencia (archivo STOP) con el sistema activo y verificar que no sale ningún envío

## 11. Respuestas fijas de autorización de trabajo

- [x] 11.1 Agregar `work_authorization` al esquema del perfil y clasificar las preguntas de autorización (autorizado / sponsorship / estado, y país nombrado); verificar con tests de etiquetas reales de Greenhouse, Lever y Ashby
- [x] 11.2 Responder esas preguntas solo con el rol en el ámbito de Argentina (ubicación del aviso) y la pregunta sin otro país; verificar con tests de los cuatro escenarios de la spec y sobre los formularios grabados
- [x] 11.3 Cargar las respuestas del candidato en `data/profile.yaml` y verificar con `jobhunt profile`

## 12. Pestaña lista para terminar a mano

- [x] 12.1 Lanzar el Chrome instalado como proceso independiente (perfil propio, CDP en 127.0.0.1) y llenar los formularios conectándose por CDP, con el Chromium de Playwright como respaldo; verificar que la pestaña sobrevive a la corrida
- [x] 12.2 Si la postulación va a la cola manual (CAPTCHA, campo sensible o sin respuesta, envío incierto), dejar la pestaña abierta con aviso y campos faltantes marcados; en modo sombra o envío confirmado, cerrarla; verificar con tests de punta a punta en Chrome invisible
- [x] 12.3 Al empezar la etapa de envío, conciliar las pestañas abiertas: confirmadas → "sent", cola manual resuelta y pestaña cerrada; sin confirmación → quedan; Chrome cerrado → se olvidan; verificar con tests
- [x] 12.4 Verificar en una corrida programada real (sesión interactiva) que la ventana aparece en el escritorio

## 13. Avisos de agregadores resueltos al ATS de la empresa

- [x] 13.1 Buscar el portal Greenhouse/Lever/Ashby de la empresa (registro primero, después por nombre) y el mismo aviso por título; postular ahí o derivar con motivo; proponer la empresa si no está en el registro; verificar con tests
- [x] 13.2 Usar el "embed" de Greenhouse cuando la empresa publica en su propio dominio, que bloquea al agente y embebe el formulario
- [x] 13.3 Probar en una corrida real con phData y Diverse Programmers

## 14. Página de pendientes

- [x] 14.1 Generar `data/pendientes.html` en cada corrida (motivo, link, CV, respuestas y borradores con copiar, comando de "hecho"); verificar con tests, incluido el escapado
- [x] 14.2 Comandos `jobhunt pendientes`, `jobhunt queue fill <n>` (formulario cargado en Chrome, sin enviar) y `jobhunt shortcut` (acceso directo en el escritorio)

## 15. Aprender de lo que completa el candidato

- [x] 15.1 Leer las pestañas pendientes en cada corrida y la foto tomada al tocar Enviar; guardar en `data/learned_answers.yaml` sin campos sensibles ni respuestas del perfil o del agente
- [x] 15.2 Reusar esas respuestas al completar formularios (texto, desplegables, casillas múltiples) y sumarlas a los hechos del perfil para el redactor y el juez; comando `jobhunt learn`
- [x] 15.3 Corregir: años de experiencia con una tecnología no se responden con el total; un desplegable sin la opción buscada queda marcado como faltante; preguntas de residencia y título
- [x] 15.4 Confirmar envíos por el historial de Chrome si el candidato cerró la pestaña o la ventana; foto del formulario en localStorage

## 16. Enterarse de todo (agregado el 2026-12-10)

- [x] 16.1 Resumen nocturno por mail (`jobhunt report`, tarea "jobhunt-report", hoy a las 13:00): corridas del día con su resultado, horarios que no corrieron, lo que hizo, lo que quedó pendiente, cola manual y costo; SMTP de Gmail con contraseña de aplicación (`jobhunt mail-setup`)
- [x] 16.2 Aviso inmediato por mail cuando falla algo en una corrida (uno por día)
- [x] 16.3 Cada etapa de la corrida falla por separado: se anota en `runs.stats.errors` y las demás siguen; un aviso que no se puede preparar se reintenta 3 veces y después pasa a la cola manual
- [x] 16.4 Navegadores de Playwright dentro del proyecto (`.playwright-browsers/`) y Chrome instalado como respaldo para el PDF del CV: la tarea programada no veía los de `%LOCALAPPDATA%` (corridas del 9 y 10/12 caídas)
- [x] 16.5 Filtro de EE. UU. con guion o paréntesis ("United States - Remote") y nueva revisión de calificados sin preparar con las reglas vigentes
- [x] 16.6 Verificar que llega el primer resumen real (enviados el 10/12 y 11/12 a las 21:00, según data/logs)
- [x] 16.7 Pasar a corridas 08:00 y 12:00 con resumen a las 13:00; las corridas programadas que arrancan después del resumen se omiten (`jobhunt run --scheduled`)

## Workflow follow-up

- Archivar el cambio con `openspec archive job-hunt-agent` una vez que el agente esté activo y verificado.

## Notas de implementación (2026-12-01)

- El código de todas las tareas pendientes ya está escrito y tiene tests con dobles (Claude, Gmail y navegador falsos). Lo que falta en cada una es su verificación real, que depende de credenciales o de tiempo: 4.3 y 7.2 (API de Claude), 5.1, 5.2 y 9.1 (OAuth de Gmail), 5.3 (registrar la tarea en Windows), 5.4 y 8.6 (una semana de corridas) y 10.x (activación).
- 3.5: We Work Remotely pasó a cobrarle al candidato por postular (WWR Pro, 20/12/2026): se sacó el adaptador y queda `sources.weworkremotely: false`.
- 3.5: aijobs.net hoy redirige a foorilla.com y no tiene feed. Queda deshabilitado (`sources.aijobs: false`). jobs.a16z.com dejó de usar Getro y no se puede leer con ese adaptador.
- Smoke test real: 5.841 avisos de 10 fuentes en 82 s, 4.862 únicos, 42 pasan las reglas. La segunda corrida es idempotente.
