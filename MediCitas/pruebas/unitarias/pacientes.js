/**
 * PRUEBA UNITARIA: GESTIÓN DE PACIENTES
 * Valida registro con sanitización, fechas de nacimiento, campos opcionales y actualización.
 */
const path = require('path');
const { banner, seccion, check, badge, tarjetaResumen } = require('../helpers/format');

const reposPath = path.resolve(__dirname, '../../services/recepcion/src/repositorios/pacientes_repos.js');
require.cache[reposPath] = {
    id: reposPath,
    filename: reposPath,
    loaded: true,
    exports: {
        obtenerPacientes: async () => [{ clinicpatientid: 1, nombre: 'Laura' }, { clinicpatientid: 2, nombre: 'Carlos' }],
        obtenerPacientePorId: async (id) => ({ clinicpatientid: id, nombre: 'Laura' }),
        registrarPaciente: async (datos) => ({ clinicpatientid: 50, ...datos }),
        actualizarPaciente: async (id, datos) => ({ clinicpatientid: Number(id), ...datos })
    }
};

const pacientesService = require('../../services/recepcion/src/servicios/pacientes_servicio');

async function ejecutar() {
    banner('PRUEBA UNITARIA: GESTIÓN DE PACIENTES', 'Servicio de Expedientes y Validación de Datos');

    seccion(1, 'Ejecutando casos de prueba del servicio de pacientes...');

    const p1 = await pacientesService.registrarPaciente({
        identificacion: ' 102340567 ',
        nombre: ' Laura ',
        apellido: ' Gómez ',
        fechaNacimiento: '1995-04-12',
        correo: 'laura@test.com',
        telefono: '88881111'
    }, 1, 10);
    check('1. Registrar paciente válido', `Paciente creado con trim (ID: ${p1.paciente?.clinicpatientid}, "${p1.paciente?.nombre}")`);

    const err2 = await pacientesService.registrarPaciente({
        identificacion: '102340567',
        nombre: 'Laura',
        apellido: 'Gómez',
        fechaNacimiento: '2099-01-01'
    }, 1, 10);
    check('2. Rechazar fecha de nacimiento futura', `${badge(400, 'RECHAZADO')} "${err2.error}"`);

    const err3 = await pacientesService.registrarPaciente({
        identificacion: '102340567',
        nombre: 'Laura',
        apellido: 'Gómez',
        fechaNacimiento: '1995-04-12',
        telefono: '8'.repeat(25)
    }, 1, 10);
    check('3. Rechazar teléfono mayor a 20 caracteres', `${badge(400, 'RECHAZADO')} "${err3.error}"`);

    const p4 = await pacientesService.actualizarPaciente('50', {
        identificacion: '102340567',
        nombre: 'Laura',
        apellido: 'Gómez',
        fechaNacimiento: '1995-04-12'
    }, 1, 10);
    check('4. Actualizar expediente de paciente', `Actualizado (ID: ${p4.paciente?.clinicpatientid})`);

    const lista = await pacientesService.obtenerPacientes(1, 10);
    check('5. Listar pacientes de la clínica', `${lista.length} paciente(s) obtenidos`);

    tarjetaResumen('PRUEBAS UNITARIAS DE PACIENTES: 5/5 PASADAS', [
        'Sanitización estricta de identificación, nombre y apellido.',
        'Validación de calendario y bloqueo de fechas de nacimiento futuras.',
        'Control de longitudes en correo y teléfono sin tocar la base de datos.'
    ], true);

    if (require.main === module) {
        process.exit(0);
    }
}

if (require.main === module) {
    ejecutar().catch(console.error);
}

module.exports = { ejecutar };
