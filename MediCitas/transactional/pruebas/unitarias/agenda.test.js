jest.mock('../../services/admin-clinica/src/repositorios/horarios_repos', () => ({
    crearHorario: jest.fn()
}));

jest.mock('../../services/admin-clinica/src/repositorios/bloqueos_repos', () => ({
    crearBloqueo: jest.fn()
}));

jest.mock('../../services/recepcion/src/repositorios/disponibilidad_repos', () => ({
    consultarDisponibilidadProfesional: jest.fn(),
    consultarDisponibilidadServicio: jest.fn()
}));

// Dependencia simulada: no estamos probando Redis.
jest.mock('../../services/admin-clinica/src/config/redis', () => ({
    deleteKeysByPattern: jest.fn()
}));

jest.mock('../../services/recepcion/src/config/redis', () => ({
    getCache: jest.fn(),
    setCache: jest.fn()
}));

const horariosRepositorio = require('../../services/admin-clinica/src/repositorios/horarios_repos');
const bloqueosRepositorio = require('../../services/admin-clinica/src/repositorios/bloqueos_repos');
const disponibilidadRepositorio = require('../../services/recepcion/src/repositorios/disponibilidad_repos');

const horariosServicio = require('../../services/admin-clinica/src/servicios/horarios_servicio');
const bloqueosServicio = require('../../services/admin-clinica/src/servicios/bloqueos_servicio');
const disponibilidadServicio = require('../../services/recepcion/src/servicios/disponibilidad_servicio');

describe('Pruebas unitarias de agenda', () => {

    beforeEach(() => {
        jest.clearAllMocks();
    });

    // 1. Crear horario correctamente
    test('Debe crear un horario cuando los datos son válidos', async () => {
        const datos = {
            profesionalId: 1,
            dia: 1,
            horaInicio: '08:00',
            horaFin: '12:00'
        };

        const horarioCreado = {
            horarioId: 1,
            ...datos
        };

        horariosRepositorio.crearHorario.mockResolvedValue(horarioCreado);

        const resultado = await horariosServicio.crearHorario(datos, 1, 5);

        expect(resultado).toEqual({
            horario: horarioCreado
        });

        expect(horariosRepositorio.crearHorario).toHaveBeenCalledWith(
            datos,
            1,
            5
        );
    });

    // 2. Rechazar horario inválido
    test('Debe rechazar un horario cuya hora final sea anterior a la inicial', async () => {
        const datos = {
            profesionalId: 1,
            dia: 1,
            horaInicio: '13:00',
            horaFin: '12:00'
        };

        const resultado = await horariosServicio.crearHorario(datos, 1, 5);

        expect(resultado).toEqual({
            error: 'La hora de finalización debe ser posterior a la hora de inicio.',
            status: 400
        });

        expect(horariosRepositorio.crearHorario).not.toHaveBeenCalled();
    });

    // 3. Crear bloqueo correctamente
    test('Debe crear un bloqueo cuando los datos son válidos', async () => {
        const datos = {
            profesionalId: 1,
            fechaInicio: '2026-11-20T09:00:00-06:00',
            fechaFin: '2026-11-20T10:00:00-06:00',
            motivo: '  Vacaciones  '
        };

        const bloqueoCreado = {
            bloqueoId: 1,
            profesionalId: 1,
            fechaInicio: datos.fechaInicio,
            fechaFin: datos.fechaFin,
            motivo: 'Vacaciones'
        };

        bloqueosRepositorio.crearBloqueo.mockResolvedValue(bloqueoCreado);

        const resultado = await bloqueosServicio.crearBloqueo(datos, 1, 5);

        expect(resultado).toEqual({
            bloqueo: bloqueoCreado
        });

        expect(bloqueosRepositorio.crearBloqueo).toHaveBeenCalledWith(
            {
                ...datos,
                motivo: 'Vacaciones'
            },
            1,
            5
        );
    });

    // 4. Rechazar bloqueo inválido
    test('Debe rechazar un bloqueo cuya fecha final sea anterior a la inicial', async () => {
        const datos = {
            profesionalId: 1,
            fechaInicio: '2026-11-20T10:00:00-06:00',
            fechaFin: '2026-11-20T09:00:00-06:00',
            motivo: 'Cita personal'
        };

        const resultado = await bloqueosServicio.crearBloqueo(datos, 1, 5);

        expect(resultado).toEqual({
            error: 'La fecha de finalización debe ser posterior a la fecha de inicio.',
            status: 400
        });

        expect(bloqueosRepositorio.crearBloqueo).not.toHaveBeenCalled();
    });

    // 5. Consultar disponibilidad de un profesional
    test('Debe consultar la disponibilidad de un profesional', async () => {
        const espacios = [
            {
                horaInicio: '08:00',
                horaFin: '08:30'
            },
            {
                horaInicio: '08:30',
                horaFin: '09:00'
            }
        ];

        disponibilidadRepositorio.consultarDisponibilidadProfesional
            .mockResolvedValue(espacios);

        const resultado = await disponibilidadServicio
            .consultarDisponibilidadProfesional(
                1,
                5,
                '10',
                '2026-11-20',
                'profesional de salud'
            );

        expect(resultado).toEqual({
            espacios,
            origen: 'db'
        });

        expect(
            disponibilidadRepositorio.consultarDisponibilidadProfesional
        ).toHaveBeenCalledWith(
            1,
            5,
            10,
            '2026-11-20'
        );
    });

    // 6. Consultar disponibilidad por servicio
    test('Debe consultar la disponibilidad de un servicio en un rango de fechas', async () => {
        const disponibilidad = [
            {
                fecha: '2026-11-20',
                espaciosDisponibles: 5
            },
            {
                fecha: '2026-11-21',
                espaciosDisponibles: 3
            }
        ];

        disponibilidadRepositorio.consultarDisponibilidadServicio
            .mockResolvedValue(disponibilidad);

        const resultado = await disponibilidadServicio
            .consultarDisponibilidadServicio(
                1,
                5,
                '3',
                '2026-11-20',
                '2026-11-21'
            );

        expect(resultado).toEqual({
            disponibilidad
        });

        expect(
            disponibilidadRepositorio.consultarDisponibilidadServicio
        ).toHaveBeenCalledWith(
            1,
            5,
            3,
            '2026-11-20',
            '2026-11-21'
        );
    });

    test('Debe rechazar horario con día fuera del rango 1..7', async () => {
        const r0 = await horariosServicio.crearHorario({ profesionalId: 1, dia: 0, horaInicio: '08:00', horaFin: '12:00' }, 1, 5);
        const r8 = await horariosServicio.crearHorario({ profesionalId: 1, dia: 8, horaInicio: '08:00', horaFin: '12:00' }, 1, 5);
        expect(r0.status).toBe(400);
        expect(r8.status).toBe(400);
    });

    test('Debe rechazar horario con horaInicio igual a horaFin', async () => {
        const res = await horariosServicio.crearHorario({ profesionalId: 1, dia: 2, horaInicio: '09:00', horaFin: '09:00' }, 1, 5);
        expect(res.status).toBe(400);
    });

    test('Debe rechazar horario con profesionalId inválido', async () => {
        const res = await horariosServicio.crearHorario({ profesionalId: -1, dia: 2, horaInicio: '08:00', horaFin: '12:00' }, 1, 5);
        expect(res.status).toBe(400);
    });

    test('Debe rechazar horario con formato de hora inválido', async () => {
        const res = await horariosServicio.crearHorario({ profesionalId: 1, dia: 2, horaInicio: '25:99', horaFin: '12:00' }, 1, 5);
        expect(res.status).toBe(400);
    });

    test('Debe rechazar bloqueo con fechaFin anterior a fechaInicio', async () => {
        const res = await bloqueosServicio.crearBloqueo(
            { profesionalId: 1, fechaInicio: '2026-12-05T14:00:00Z', fechaFin: '2026-12-05T10:00:00Z', motivo: 'Error' },
            1,
            5
        );
        expect(res.status).toBe(400);
    });

    test('Debe rechazar bloqueo con profesionalId cero', async () => {
        const res = await bloqueosServicio.crearBloqueo(
            { profesionalId: 0, fechaInicio: '2026-12-05T08:00:00Z', fechaFin: '2026-12-05T12:00:00Z', motivo: 'Congreso' },
            1,
            5
        );
        expect(res.status).toBe(400);
    });

    test('Debe rechazar bloqueo con fechas malformadas', async () => {
        const res = await bloqueosServicio.crearBloqueo(
            { profesionalId: 1, fechaInicio: 'no-es-fecha', fechaFin: '2026-12-05T12:00:00Z', motivo: 'Test' },
            1,
            5
        );
        expect(res.status).toBe(400);
    });

    test('Debe rechazar consulta de disponibilidad profesional con fecha inválida', async () => {
        const res = await disponibilidadServicio.consultarDisponibilidadProfesional(1, 5, '1', '2026-02-30');
        expect(res.status).toBe(400);
    });

    test('Debe rechazar consulta de disponibilidad profesional con ID inválido', async () => {
        const res = await disponibilidadServicio.consultarDisponibilidadProfesional(1, 5, '0', '2026-11-20');
        expect(res.status).toBe(400);
    });

    test('Debe rechazar consulta de disponibilidad servicio con rango invertido', async () => {
        const res = await disponibilidadServicio.consultarDisponibilidadServicio(1, 5, '3', '2026-11-25', '2026-11-20');
        expect(res.status).toBe(400);
    });
});
