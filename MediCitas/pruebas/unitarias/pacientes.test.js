jest.mock('../../services/recepcion/src/repositorios/pacientes_repos', () => ({
    obtenerPacientes: jest.fn(),
    obtenerPacientePorId: jest.fn(),
    registrarPaciente: jest.fn(),
    actualizarPaciente: jest.fn()
}));

const pacientesService = require('../../services/recepcion/src/servicios/pacientes_servicio');
const pacientesRepositorio = require('../../services/recepcion/src/repositorios/pacientes_repos');

describe('Pruebas unitarias del servicio de pacientes', () => {
    beforeEach(() => {
        jest.clearAllMocks();
    });

    const datosValidos = {
        identificacion: ' 102340567 ',
        nombre: ' Laura ',
        apellido: ' Gómez ',
        fechaNacimiento: '1995-04-12',
        correo: 'laura@test.com',
        telefono: '88881111'
    };

    test('1. Registrar paciente válido sanitizando espacios en blanco', async () => {
        const esperado = { clinicpatientid: 1, nombre: 'Laura' };
        pacientesRepositorio.registrarPaciente.mockResolvedValue(esperado);

        const res = await pacientesService.registrarPaciente(datosValidos, 1, 10);

        expect(res).toEqual({ paciente: esperado });
        expect(pacientesRepositorio.registrarPaciente).toHaveBeenCalledWith(
            {
                identificacion: '102340567',
                nombre: 'Laura',
                apellido: 'Gómez',
                fechaNacimiento: '1995-04-12',
                correo: 'laura@test.com',
                telefono: '88881111'
            },
            1,
            10
        );
    });

    test('2. Registrar paciente sin campos opcionales (correo y teléfono null)', async () => {
        pacientesRepositorio.registrarPaciente.mockResolvedValue({ clinicpatientid: 2 });

        const res = await pacientesService.registrarPaciente(
            { identificacion: '123456', nombre: 'Ana', apellido: 'Mora', fechaNacimiento: '1990-01-15' },
            1,
            10
        );

        expect(res).toEqual({ paciente: { clinicpatientid: 2 } });
        expect(pacientesRepositorio.registrarPaciente).toHaveBeenCalledWith(
            expect.objectContaining({ correo: null, telefono: null }),
            1,
            10
        );
    });

    test('3. Rechazar registro con body vacío o nulo', async () => {
        const res = await pacientesService.registrarPaciente(null, 1, 10);
        expect(res).toEqual({ error: 'Los datos obligatorios son inválidos.', status: 400 });
        expect(pacientesRepositorio.registrarPaciente).not.toHaveBeenCalled();
    });

    test('4. Rechazar identificación vacía', async () => {
        const res = await pacientesService.registrarPaciente({ ...datosValidos, identificacion: '   ' }, 1, 10);
        expect(res.status).toBe(400);
    });

    test('5. Rechazar identificación mayor a 12 caracteres', async () => {
        const res = await pacientesService.registrarPaciente({ ...datosValidos, identificacion: '1234567890123' }, 1, 10);
        expect(res.status).toBe(400);
    });

    test('6. Rechazar nombre vacío', async () => {
        const res = await pacientesService.registrarPaciente({ ...datosValidos, nombre: '' }, 1, 10);
        expect(res.status).toBe(400);
    });

    test('7. Rechazar nombre mayor a 25 caracteres', async () => {
        const res = await pacientesService.registrarPaciente({ ...datosValidos, nombre: 'A'.repeat(26) }, 1, 10);
        expect(res.status).toBe(400);
    });

    test('8. Rechazar apellido vacío', async () => {
        const res = await pacientesService.registrarPaciente({ ...datosValidos, apellido: ' ' }, 1, 10);
        expect(res.status).toBe(400);
    });

    test('9. Rechazar apellido mayor a 25 caracteres', async () => {
        const res = await pacientesService.registrarPaciente({ ...datosValidos, apellido: 'B'.repeat(26) }, 1, 10);
        expect(res.status).toBe(400);
    });

    test('10. Rechazar fecha de nacimiento con formato inválido', async () => {
        const res = await pacientesService.registrarPaciente({ ...datosValidos, fechaNacimiento: '12/04/1995' }, 1, 10);
        expect(res).toEqual({ error: 'La fecha de nacimiento no es válida.', status: 400 });
    });

    test('11. Rechazar fecha de nacimiento inexistente en calendario (30 de febrero)', async () => {
        const res = await pacientesService.registrarPaciente({ ...datosValidos, fechaNacimiento: '1995-02-30' }, 1, 10);
        expect(res).toEqual({ error: 'La fecha de nacimiento no es válida.', status: 400 });
    });

    test('12. Rechazar fecha de nacimiento futura', async () => {
        const res = await pacientesService.registrarPaciente({ ...datosValidos, fechaNacimiento: '2099-01-01' }, 1, 10);
        expect(res).toEqual({ error: 'La fecha de nacimiento no es válida.', status: 400 });
    });

    test('13. Rechazar correo mayor a 100 caracteres', async () => {
        const res = await pacientesService.registrarPaciente(
            { ...datosValidos, correo: `${'a'.repeat(95)}@test.com` },
            1,
            10
        );
        expect(res).toEqual({ error: 'Correo o teléfono inválido.', status: 400 });
    });

    test('14. Rechazar teléfono mayor a 20 caracteres', async () => {
        const res = await pacientesService.registrarPaciente({ ...datosValidos, telefono: '8'.repeat(21) }, 1, 10);
        expect(res).toEqual({ error: 'Correo o teléfono inválido.', status: 400 });
    });

    test('15. Rechazar teléfono no string (número)', async () => {
        const res = await pacientesService.registrarPaciente({ ...datosValidos, telefono: 88881111 }, 1, 10);
        expect(res).toEqual({ error: 'Correo o teléfono inválido.', status: 400 });
    });

    test('16. Actualizar paciente correctamente con ID válido', async () => {
        pacientesRepositorio.actualizarPaciente.mockResolvedValue({ clinicpatientid: 5, nombre: 'Laura' });

        const res = await pacientesService.actualizarPaciente('5', datosValidos, 1, 10);

        expect(res).toEqual({ paciente: { clinicpatientid: 5, nombre: 'Laura' } });
        expect(pacientesRepositorio.actualizarPaciente).toHaveBeenCalledTimes(1);
    });

    test('17. Rechazar actualización con ID cero o negativo', async () => {
        const res0 = await pacientesService.actualizarPaciente('0', datosValidos, 1, 10);
        const resNeg = await pacientesService.actualizarPaciente('-3', datosValidos, 1, 10);

        expect(res0).toEqual({ error: 'El ID del paciente debe ser un entero positivo.', status: 400 });
        expect(resNeg).toEqual({ error: 'El ID del paciente debe ser un entero positivo.', status: 400 });
        expect(pacientesRepositorio.actualizarPaciente).not.toHaveBeenCalled();
    });

    test('18. Rechazar actualización con ID alfanumérico', async () => {
        const res = await pacientesService.actualizarPaciente('abc', datosValidos, 1, 10);
        expect(res.status).toBe(400);
    });

    test('19. Listar pacientes delega al repositorio con clinicId y auditPersonId', async () => {
        const lista = [{ clinicpatientid: 1 }, { clinicpatientid: 2 }];
        pacientesRepositorio.obtenerPacientes.mockResolvedValue(lista);

        const res = await pacientesService.obtenerPacientes(1, 10);

        expect(res).toEqual(lista);
        expect(pacientesRepositorio.obtenerPacientes).toHaveBeenCalledWith(1, 10);
    });

    test('20. Buscar paciente por ID delega correctamente al repositorio', async () => {
        const pac = { clinicpatientid: 7, nombre: 'Carlos' };
        pacientesRepositorio.obtenerPacientePorId.mockResolvedValue(pac);

        const res = await pacientesService.obtenerPacientePorId(7, 1, 10);

        expect(res).toEqual(pac);
        expect(pacientesRepositorio.obtenerPacientePorId).toHaveBeenCalledWith(7, 1, 10);
    });
});
