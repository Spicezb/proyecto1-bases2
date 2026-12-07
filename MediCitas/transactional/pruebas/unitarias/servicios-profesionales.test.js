jest.mock('../../services/admin-clinica/src/config/redis', () => ({
    getCache: jest.fn(),
    setCache: jest.fn(),
    deleteCache: jest.fn(),
    deleteKeysByPattern: jest.fn(),
    isRedisReady: jest.fn(() => false),
    redisClient: {},
    DEFAULT_TTL: 900
}));

jest.mock('../../services/admin-clinica/src/repositorios/servicios_repos', () => ({
    registrarServicio: jest.fn(),
    actualizarServicio: jest.fn()
}));

jest.mock('../../services/admin-clinica/src/repositorios/profesionales_repos', () => ({
    registrarProfesional: jest.fn(),
    asociarServicio: jest.fn()
}));

const serviciosService = require('../../services/admin-clinica/src/servicios/servicios_servicio');
const profesionalesService = require('../../services/admin-clinica/src/servicios/profesionales_servicio');

const serviciosRepositorio = require('../../services/admin-clinica/src/repositorios/servicios_repos');
const profesionalesRepositorio = require('../../services/admin-clinica/src/repositorios/profesionales_repos');

describe('Pruebas unitarias de servicios y profesionales', () => {
    beforeEach(() => {
        jest.clearAllMocks();
    });

    test('1. Registrar servicio correctamente', async () => {
        const datos = {
            nombre: 'Consulta general',
            especialidadId: 1,
            duracion: 30
        };

        const servicio = { serviceId: 1, nombre: 'Consulta general' };

        serviciosRepositorio.registrarServicio.mockResolvedValue(servicio);

        const resultado = await serviciosService.registrarServicio(datos, 1, 5);

        expect(resultado).toEqual({ servicio });
        expect(serviciosRepositorio.registrarServicio).toHaveBeenCalledWith(
            datos, 1, 5
        );
    });

    test('2. Rechazar registro de servicio inválido', async () => {
        const resultado = await serviciosService.registrarServicio({
            nombre: 'Consulta general',
            especialidadId: 1,
            duracion: 0
        }, 1, 5);

        expect(resultado).toEqual({
            error: 'La duración debe ser un número entero positivo mayor a cero (en minutos).',
            status: 400
        });

        expect(serviciosRepositorio.registrarServicio).not.toHaveBeenCalled();
    });

    test('3. Actualizar servicio correctamente', async () => {
        const servicio = { serviceId: 1, duracion: 45 };

        serviciosRepositorio.actualizarServicio.mockResolvedValue(servicio);

        const resultado = await serviciosService.actualizarServicio(
            '1', { duracion: 45, activo: true }, 1, 5
        );

        expect(resultado).toEqual({ servicio });
        expect(serviciosRepositorio.actualizarServicio).toHaveBeenCalledWith(
            1, { duracion: 45, activo: true }, 1, 5
        );
    });

    test('4. Registrar profesional correctamente', async () => {
        const datos = {
            usuarioId: 10,
            licencia: 'MED-123',
            especialidades: [1, 2]
        };

        const profesional = { professionalId: 1, licencia: 'MED-123' };

        profesionalesRepositorio.registrarProfesional.mockResolvedValue(profesional);

        const resultado = await profesionalesService.registrarProfesional(
            datos, 1, 5
        );

        expect(resultado).toEqual({ profesional });
        expect(profesionalesRepositorio.registrarProfesional).toHaveBeenCalledWith(
            datos, 1, 5
        );
    });

    test('5. Rechazar registro de profesional inválido', async () => {
        const resultado = await profesionalesService.registrarProfesional({
            usuarioId: 10,
            licencia: 'MED-123',
            especialidades: [1, 1]
        }, 1, 5);

        expect(resultado).toEqual({
            error: 'Las especialidades deben ser IDs válidos y sin duplicados.',
            status: 400
        });

        expect(profesionalesRepositorio.registrarProfesional).not.toHaveBeenCalled();
    });

    test('6. Asociar servicio a profesional', async () => {
        const respuesta = { asociado: true };

        profesionalesRepositorio.asociarServicio.mockResolvedValue(respuesta);

        const resultado = await profesionalesService.asociarServicio(
            '1', '2', 1, 5
        );

        expect(resultado).toEqual({ resultado: respuesta });
        expect(profesionalesRepositorio.asociarServicio).toHaveBeenCalledWith(
            1, 2, 1, 5
        );
    });

    test('7. Rechazar servicio con nombre vacío', async () => {
        const res = await serviciosService.registrarServicio({ nombre: '  ', especialidadId: 1, duracion: 30 }, 1, 5);
        expect(res.status).toBe(400);
    });

    test('8. Rechazar servicio con duración negativa o decimal', async () => {
        const rNeg = await serviciosService.registrarServicio({ nombre: 'Test', especialidadId: 1, duracion: -15 }, 1, 5);
        const rDec = await serviciosService.registrarServicio({ nombre: 'Test', especialidadId: 1, duracion: 15.5 }, 1, 5);
        expect(rNeg.status).toBe(400);
        expect(rDec.status).toBe(400);
    });

    test('9. Rechazar servicio con especialidadId inválido', async () => {
        const res = await serviciosService.registrarServicio({ nombre: 'Test', especialidadId: 0, duracion: 30 }, 1, 5);
        expect(res.status).toBe(400);
    });

    test('10. Rechazar actualización de servicio con ID inválido', async () => {
        const res = await serviciosService.actualizarServicio('0', { duracion: 30, activo: true }, 1, 5);
        expect(res.status).toBe(400);
    });

    test('11. Rechazar actualización de servicio con duración inválida', async () => {
        const res = await serviciosService.actualizarServicio('1', { duracion: 0, activo: true }, 1, 5);
        expect(res.status).toBe(400);
    });

    test('12. Rechazar profesional sin licencia', async () => {
        const res = await profesionalesService.registrarProfesional({ usuarioId: 10, licencia: '  ', especialidades: [1] }, 1, 5);
        expect(res.status).toBe(400);
    });

    test('13. Rechazar profesional con especialidades inválidas (ID 0 o no arreglo)', async () => {
        const rZero = await profesionalesService.registrarProfesional({ usuarioId: 10, licencia: 'MED-9', especialidades: [0] }, 1, 5);
        const rStr = await profesionalesService.registrarProfesional({ usuarioId: 10, licencia: 'MED-9', especialidades: 'cardiologia' }, 1, 5);
        expect(rZero.status).toBe(400);
        expect(rStr.status).toBe(400);
    });

    test('14. Rechazar asociación de servicio con IDs no positivos', async () => {
        const r1 = await profesionalesService.asociarServicio('0', '2', 1, 5);
        const r2 = await profesionalesService.asociarServicio('1', 'abc', 1, 5);
        expect(r1.status).toBe(400);
        expect(r2.status).toBe(400);
    });
});
