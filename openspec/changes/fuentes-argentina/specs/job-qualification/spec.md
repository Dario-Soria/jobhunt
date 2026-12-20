# Spec Delta

## ADDED Requirements

### Requirement: Familias de títulos objetivo
El sistema SHALL reconocer como rol objetivo o adyacente los títulos de cuatro familias, en inglés y en español: preventa (solutions o sales engineer, presales, solutions consultant, value engineer), posventa y entrega (implementación, servicios profesionales, technical account manager, customer o client architect, customer success engineer, delivery o engagement manager), constructor de IA (forward deployed, applied AI, AI engineer, agentes, AI enablement) y automatización e integraciones.

#### Scenario: Título de preventa en español
- **WHEN** un aviso es "Preventa Sr. | Cloud & IA"
- **THEN** el sistema lo trata como rol objetivo

#### Scenario: Título de posventa
- **WHEN** un aviso es "Strategic Client Architect" o "Implementation Consultant"
- **THEN** el sistema lo trata como rol objetivo o adyacente, no como título fuera de la lista

#### Scenario: Título de automatización
- **WHEN** un aviso es "RPA Automation Consultant"
- **THEN** el sistema lo trata como rol adyacente

### Requirement: Descarte por idioma portugués
El sistema SHALL descartar por regla, sin gastar en el LLM, los avisos cuyo título está en portugués o que exigen portugués.

#### Scenario: Título en portugués
- **WHEN** un aviso es "Arquiteto(a) de Soluções Sênior"
- **THEN** el sistema lo descarta con el motivo "idioma: portugués"

#### Scenario: Portugués como requisito
- **WHEN** el título o la descripción piden portugués fluido o avanzado como requisito
- **THEN** el sistema lo descarta con el motivo "idioma: portugués"

#### Scenario: Portugués deseable
- **WHEN** la descripción menciona portugués solo como deseable o como una ventaja
- **THEN** el sistema no lo descarta por idioma

### Requirement: Presencial o híbrido solo en Buenos Aires
El sistema SHALL aceptar avisos presenciales o híbridos solo cuando están en la Ciudad de Buenos Aires o en la provincia de Buenos Aires, cualquiera sea la fuente.

#### Scenario: Híbrido en Buenos Aires
- **WHEN** un aviso es híbrido en Buenos Aires
- **THEN** el sistema lo considera elegible por ubicación

#### Scenario: Presencial o híbrido en otra provincia
- **WHEN** un aviso es presencial o híbrido en Córdoba, Argentina
- **THEN** el sistema lo descarta con el motivo de ubicación

#### Scenario: Otra provincia sin dato de modalidad
- **WHEN** un aviso está ubicado en otra provincia argentina y no dice si es remoto, híbrido o presencial
- **THEN** el sistema lo trata como ubicación ambigua y decide con la descripción completa

### Requirement: Las cuatro familias valen igual al puntuar
El sistema MUST puntuar el encaje del candidato contra lo que pide cada aviso tratando como igualmente objetivo a las cuatro familias de títulos, y MUST NOT bajar el puntaje porque el rol sea de ingeniería interna en vez de cara al cliente, ni al revés.

#### Scenario: Rol de constructor de IA sin trato con clientes
- **WHEN** un aviso de ingeniería de agentes de IA no incluye preventa ni trato con clientes
- **THEN** el puntaje no baja por ese motivo y solo refleja la experiencia, la seniority y los requisitos que el candidato no cumple

### Requirement: Segunda opinión cerca del umbral
El sistema MUST pedir una segunda opinión a un modelo mejor para todo puntaje que quede cerca del umbral, por arriba o por abajo, en bandas configurables, y MUST usar ese segundo puntaje para decidir.

#### Scenario: Puntaje apenas por debajo del umbral
- **WHEN** el modelo chico puntúa un aviso entre el umbral menos la banda de rescate y el umbral menos uno
- **THEN** el sistema lo vuelve a puntuar con el modelo mejor y lo califica solo si ese segundo puntaje alcanza el umbral

#### Scenario: Puntaje lejos del umbral
- **WHEN** el modelo chico puntúa un aviso por debajo de la banda de rescate
- **THEN** el sistema lo descarta sin pedir segunda opinión

### Requirement: Sin corte por antigüedad en intermediarias
El sistema MUST calificar y preparar los avisos de las empresas configuradas como intermediarias de contratación sin importar su fecha de publicación, mientras sigan publicados en su portal.

#### Scenario: Aviso viejo de una intermediaria
- **WHEN** una intermediaria configurada tiene publicado un aviso de hace varios meses
- **THEN** el sistema le aplica las reglas y el puntaje como a un aviso reciente

#### Scenario: Aviso viejo de otra empresa
- **WHEN** una empresa que no está configurada como intermediaria tiene un aviso más viejo que la ventana
- **THEN** el sistema lo descarta por antigüedad sin gastar en puntuarlo

#### Scenario: Una empresa pasa a ser intermediaria
- **WHEN** se agrega una empresa a la lista de intermediarias y tiene avisos descartados por antigüedad que siguen publicados
- **THEN** el sistema vuelve a calificar esos avisos en la corrida siguiente

### Requirement: Repuntuar cuando cambia el criterio
El sistema MUST volver a puntuar los avisos descartados por puntaje que siguen publicados cuando cambia el criterio de puntaje, igual que cuando cambia el perfil, y MUST NOT volver a puntuarlos mientras ninguno de los dos cambie.

#### Scenario: Cambia el criterio de puntaje
- **WHEN** el criterio de puntaje cambia entre dos corridas
- **THEN** la corrida siguiente vuelve a puntuar los avisos descartados por puntaje que siguen dentro de la ventana
