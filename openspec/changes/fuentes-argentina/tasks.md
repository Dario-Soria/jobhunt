# Tasks

## 1. Títulos e idioma

- [x] 1.1 Ampliar las listas de rol objetivo y adyacente con las familias A a D en inglés y español, y verificar con pruebas de títulos reales de cada familia en `tests/test_qualify.py`
- [x] 1.2 Descartar por regla los avisos en portugués o que exigen portugués, y verificar con pruebas de título en portugués, portugués exigido, portugués deseable y títulos en español que no deben caer
- [x] 1.3 Ampliar `search_queries`, `getonbrd_queries` y agregar `linkedin.queries` en `config.example.yaml`, y verificar con una prueba que los términos por defecto cubren las cuatro familias

## 2. Presencial o híbrido solo en Buenos Aires

- [x] 2.1 Agregar a la elegibilidad geográfica el caso de provincia argentina que no es Buenos Aires (descarta con señal de presencial o híbrido, ambiguo sin dato, elegible si es remoto), y verificar con pruebas de Córdoba híbrido, Neuquén sin dato, Rosario remoto y Buenos Aires híbrido
- [x] 2.2 Actualizar el prompt de elegibilidad del LLM para aceptar presencial o híbrido solo en Buenos Aires, y verificar con la prueba de prompts

## 3. LinkedIn público como fuente

- [x] 3.1 Crear `sources/linkedin.py` (búsqueda por tarjetas, filtro por título, tope y rotación de términos, corte ante límite de ritmo, error total como excepción) y registrarla; verificar con `tests/test_linkedin.py` usando un scraper simulado
- [x] 3.2 Leer la descripción de un aviso de LinkedIn desde su página pública en `qualify/fulltext.py`, con intervalo mínimo por host, y verificar con una prueba sobre HTML grabado y con una lectura real de un aviso
- [x] 3.3 Habilitar la fuente y sus opciones en `config.example.yaml`, documentarla en `README.md`, y verificar que el resumen diario muestra sus errores con una prueba de fuente caída

## 4. Registro orientado a Argentina

- [x] 4.1 Dar de alta sola a la empresa cuando el aviso elegible está en su portal (activa, origen automático), dejarla propuesta si el portal no tiene el aviso y recordar las que no tienen portal; verificar con pruebas de los tres casos
- [x] 4.2 Mostrar las altas automáticas en el resumen diario y en `jobhunt companies`, y verificar con una prueba del resumen
- [x] 4.3 Aplicar la ventana de primera lectura a los avisos de empresas recién incorporadas, y verificar con pruebas de empresa nueva y de empresa con más de tres días
- [x] 4.4 Sembrar en `companies.yaml` los portales con avisos en Argentina o LATAM cuya identidad se confirmó, y verificar que cada entrada responde en su API pública

## 5. Integración

- [x] 5.1 Correr toda la batería de pruebas y verificar que pasa
- [x] 5.2 Correr recolección y calificación reales contra una copia de la base, y verificar que LinkedIn trae avisos, que las empresas sembradas aportan avisos de Argentina o LATAM y que no hay errores nuevos
- [x] 5.3 Hacer que el `config.yaml` del usuario tome `search_queries` y `getonbrd_queries` del ejemplo (tenía copiadas las listas viejas, que tapaban las nuevas) y verificar que la configuración carga con las familias A–D

## 6. Ajustes después de la primera corrida real

- [x] 6.1 Igualar las cuatro familias en el criterio de puntaje (antes pesaba preventa y trato con clientes) y verificar con una prueba del texto del criterio
- [x] 6.2 Pedir segunda opinión también para los puntajes de 60 a 69 (`thresholds.rescue_band`) y verificar con pruebas de rescate, de confirmación del descarte y de puntaje lejano
- [x] 6.3 No cortar por antigüedad los avisos de las intermediarias (`limits.no_age_limit_companies`), ni al calificar ni al preparar, y recuperar los que ya se habían descartado por viejos; verificar con pruebas
- [x] 6.4 Guardar el criterio junto con el perfil en la huella del puntaje para que un cambio de criterio vuelva a puntuar, y verificar con una prueba
