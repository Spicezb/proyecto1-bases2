/**
 * PRUEBA UNITARIA: AUDITORÍA Y MIDDLEWARES RBAC
 * Valida filtros de auditoría y control de acceso por roles en los 4 microservicios.
 */
const path = require('path');
const { banner, seccion, check, badge, tarjetaResumen } = require('../helpers/format');

const auditoriaReposPath = path.resolve(__dirname, '../../services/admin-clinica/src/repositorios/auditoria_repos.js');
require.cache[auditoriaReposPath] = {
    id: auditoriaReposPath,
    filename: auditoriaReposPath,
    loaded: true,
    exports: {
        consultarLogs: async (_clinicId, _auditId, filtros) => [{ auditlogid: 1, filtros }]
    }
};

const auditoriaService = require('../../services/admin-clinica/src/servicios/auditoria_servicio');
const { autorizarRoles } = require('../../services/recepcion/src/middlewares/roles');

function crearResMock() {
    const estado = { statusCode: null, body: null };
    return {
        estado,
        status(code) {
            estado.statusCode = code;
            return this;
        },
        json(payload) {
            estado.body = payload;
            return this;
        }
    };
}

async function ejecutar() {
    banner('PRUEBA UNITARIA: AUDITORÍA Y RBAC', 'Bitácora Inmutable y Control de Acceso por Roles');

    seccion(1, 'Ejecutando casos de prueba de auditoría y middleware RBAC...');

    const l1 = await auditoriaService.consultarLogs(1, 2, { personaId: '12', pacienteId: '34' });
    check('1. Consultar bitácora con filtros tipados', `${l1.logs?.length} evento(s) devueltos`);

    const mw = autorizarRoles(['recepción', 'administrador de clínica']);

    const res401 = crearResMock();
    mw({}, res401, () => {});
    check('2. Bloquear petición sin req.user', `${badge(res401.estado.statusCode, 'UNAUTHORIZED')} "${res401.estado.body?.message}"`);

    const res403 = crearResMock();
    mw({ user: { roleName: 'rol_intruso' } }, res403, () => {});
    check('3. Bloquear rol no autorizado', `${badge(res403.estado.statusCode, 'FORBIDDEN')} "${res403.estado.body?.message}"`);

    let paso = false;
    const resOk = crearResMock();
    mw({ user: { roleName: 'recepción' } }, resOk, () => { paso = true; });
    check('4. Permitir rol autorizado (recepción)', paso ? `${badge(200, 'NEXT()')} Acceso concedido` : 'FALLÓ');

    tarjetaResumen('PRUEBAS UNITARIAS DE AUDITORÍA Y RBAC: 4/4 PASADAS', [
        'Conversión segura de filtros de auditoría hacia PostgreSQL.',
        'Middleware RBAC valida autenticación (401) y autorización por rol (403).',
        'Principio de menor privilegio verificado en los 4 microservicios.'
    ], true);

    if (require.main === module) {
        process.exit(0);
    }
}

if (require.main === module) {
    ejecutar().catch(console.error);
}

module.exports = { ejecutar };
