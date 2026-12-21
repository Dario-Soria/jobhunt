# Spec Delta

## ADDED Requirements

### Requirement: Búsqueda pública de empleos de LinkedIn
El sistema SHALL buscar avisos en la búsqueda pública de empleos de LinkedIn para los términos y ubicaciones configurados (por defecto Argentina), y MUST NOT usar la cuenta, la sesión, las cookies ni las credenciales del candidato.

#### Scenario: Corrida con LinkedIn habilitado
- **WHEN** la fuente LinkedIn está habilitada y se dispara una corrida
- **THEN** el sistema busca cada término configurado en cada ubicación configurada, sin iniciar sesión, y registra cuántos avisos obtuvo

#### Scenario: Título fuera de las listas
- **WHEN** la búsqueda devuelve un aviso cuyo título no es de rol objetivo ni adyacente
- **THEN** el sistema no lo registra como oportunidad

#### Scenario: Texto completo del aviso
- **WHEN** un aviso de LinkedIn pasa los filtros por reglas
- **THEN** el sistema lee la descripción en la página pública de ese aviso antes de puntuarlo, y si no puede leerla en tres corridas seguidas lo descarta con ese motivo a la vista

### Requirement: Ritmo y fallas de la búsqueda de LinkedIn
El sistema MUST limitar la cantidad de búsquedas de LinkedIn por corrida a un tope configurable, y MUST dejar de consultar a LinkedIn en la corrida apenas este limite el ritmo.

#### Scenario: Más términos que el tope
- **WHEN** hay más términos configurados que el tope de búsquedas por corrida
- **THEN** el sistema busca solo hasta el tope y rota los términos entre corridas para cubrirlos todos

#### Scenario: LinkedIn limita el ritmo
- **WHEN** LinkedIn responde con límite de ritmo o bloqueo en una búsqueda
- **THEN** el sistema no hace más búsquedas en LinkedIn en esa corrida, conserva los avisos ya obtenidos y el error aparece en el resumen diario

#### Scenario: LinkedIn corta una búsqueda que ya trajo avisos
- **WHEN** LinkedIn limita el ritmo en una búsqueda después de haber devuelto avisos de ella
- **THEN** el sistema conserva esos avisos y la corrida siguiente arranca por la búsqueda siguiente, sin repetir esa

#### Scenario: LinkedIn corta una búsqueda que no trajo nada
- **WHEN** LinkedIn limita el ritmo en una búsqueda sin haber devuelto ningún aviso de ella
- **THEN** la corrida siguiente arranca por esa misma búsqueda

#### Scenario: Ninguna búsqueda funciona
- **WHEN** fallan todas las búsquedas de LinkedIn de la corrida
- **THEN** la fuente queda registrada con error (no como "0 avisos") y el error aparece en el resumen diario

### Requirement: Búsquedas por familias de títulos
Las fuentes que buscan por texto SHALL usar términos de cuatro familias de títulos, en inglés y en español: preventa, posventa y entrega, constructor de IA, y automatización e integraciones.

#### Scenario: Términos por defecto
- **WHEN** el candidato no configuró términos propios
- **THEN** las búsquedas incluyen al menos un término de cada una de las cuatro familias

### Requirement: Alta automática de empresas que contratan en Argentina
El sistema SHALL agregar una empresa al registro, activa y sin aprobación del candidato, cuando un aviso suyo elegible por ubicación, visto en una fuente que no es su portal, se encuentra publicado en el portal público de la empresa (Greenhouse, Lever o Ashby).

#### Scenario: El aviso está en el portal de la empresa
- **WHEN** un aviso elegible por ubicación de una empresa que no está en el registro aparece con el mismo título en su portal público
- **THEN** la empresa queda activa en el registro con ese portal, la postulación del aviso apunta al portal, y el alta aparece en el resumen diario

#### Scenario: Hay un portal con ese nombre pero el aviso no está
- **WHEN** existe un portal público con el nombre de la empresa pero el aviso no figura en él
- **THEN** la empresa queda propuesta, no activa, con el portal encontrado como dato para que el candidato decida

#### Scenario: La empresa no tiene portal público conocido
- **WHEN** no se encuentra un portal de Greenhouse, Lever o Ashby para la empresa
- **THEN** el sistema lo recuerda y no vuelve a buscarlo en cada aviso de esa empresa

### Requirement: Primera lectura de una empresa nueva
El sistema SHALL calificar los avisos de una empresa recién incorporada al registro con una ventana de antigüedad más larga que la de los avisos diarios (por defecto 14 días), durante los primeros días desde su alta.

#### Scenario: Empresa sembrada con avisos de la semana pasada
- **WHEN** una empresa entra al registro y su portal tiene un aviso publicado hace 6 días
- **THEN** el aviso se califica en lugar de descartarse por antigüedad

#### Scenario: Empresa que ya lleva tiempo en el registro
- **WHEN** una empresa lleva más de tres días en el registro y aparece un aviso suyo publicado hace 6 días
- **THEN** se aplica la ventana normal y el aviso se descarta por antigüedad
