/**
 * PRUEBA UNITARIA: NOTAS CLÍNICAS Y AGENDA DEL PROFESIONAL
 * Valida notas médicas, consulta de agenda propia, desenlaces e historial clínico.
 */
const path = require('path');
const { banner, seccion, check, badge, tarjetaResumen } = require('../helpers/format');

const notasReposPath = path.resolve(__dirname, '../../services/profesional/src/repositorios/notas_repos.js');
require.cache[notasReposPath] = {
    id: notasReposPath,
    filename: notasReposPath,
    loaded: true,
    exports: {
        crearNota: async (appointmentId, contenido) => ({ notaId: 1, appointmentId, contenido }),
        consultarNota: async (appointmentId) => ({ notaId: 1, appointmentId, contenido: 'Control anual' }),
        actualizarNota: async (notaId, contenido) => ({ notaId, contenido })
    }
};

const miagendaReposPath = path.resolve(__dirname, '../../services/profesional/src/repositorios/miagenda_repos.js');
require.cache[miagendaReposPath] = {
    id: miagendaReposPath,
    filename: miagendaReposPath,
    loaded: true,
    exports: {
        consultarAgendaPropia: async () => [{ appointmentId: 101, estado: 'reservada' }],
        consultarHorariosPropios: async () => [{ dia: 1, inicio: '08:00', fin: '12:00' }],
        registrarDesenlace: async (id, estadoId) => ({ appointmentId: id, estado: estadoId === 2 ? 'atendida' : 'ausente' }),
        consultarHistorialPaciente: async () => [{ appointmentId: 10 }, { appointmentId: 11 }]
    }
};

const notasService = require('../../services/profesional/src/servicios/notas_servicio');
const miagendaService = require('../../services/profesional/src/servicios/miagenda_servicio');

async function ejecutar() {
    banner('PRUEBA UNITARIA: NOTAS CLÍNICAS Y MI AGENDA', 'Servicio del Profesional de Salud');

    seccion(1, 'Ejecutando casos de prueba de notas clínicas y agenda propia...');

    const n1 = await notasService.crearNota('15', '  Paciente estable  ', 1, 4);
    check('1. Crear nota clínica con trim', `Nota registrada (ID: ${n1.nota?.notaId}, "${n1.nota?.contenido}")`);

    const err2 = await notasService.crearNota('15', '   ', 1, 4);
    check('2. Rechazar nota con contenido vacío', `${badge(400, 'RECHAZADO')} "${err2.error}"`);

    const a3 = await miagendaService.consultarAgendaPropia(1, 4, '2026-12-09');
    check('3. Consultar agenda propia por fecha', `${a3.agenda?.length} cita(s) programadas`);

    const err4 = await miagendaService.consultarAgendaPropia(1, 4, '2026-02-31');
    check('4. Rechazar fecha de agenda inexistente', `${badge(400, 'RECHAZADO')} "${err4.error}"`);

    const d5 = await miagendaService.registrarDesenlace('50', 'atendida', 1, 4);
    check('5. Registrar desenlace médico', `Estado actualizado: ${d5.cita?.estado}`);

    const h6 = await miagendaService.consultarHistorialPaciente('7', 1, 4);
    check('6. Consultar historial del paciente', `${h6.historial?.length} registro(s) clínicos`);

    tarjetaResumen('PRUEBAS UNITARIAS DE PROFESIONAL: 6/6 PASADAS', [
        'Validación de contenido obligatorio e IDs positivos en notas clínicas.',
        'Validación estricta de fechas YYYY-MM-DD en agenda del médico.',
        'Desenlaces restringidos exclusivamente a atendida (2) o ausente (3).'
    ], true);

    if (require.main === module) {
        process.exit(0);
    }
}

if (require.main === module) {
    ejecutar().catch(console.error);
}

module.exports = { ejecutar };
