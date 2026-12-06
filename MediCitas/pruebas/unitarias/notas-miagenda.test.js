jest.mock('../../services/profesional/src/repositorios/notas_repos', () => ({
    crearNota: jest.fn(),
    consultarNota: jest.fn(),
    actualizarNota: jest.fn()
}));

jest.mock('../../services/profesional/src/repositorios/miagenda_repos', () => ({
    consultarAgendaPropia: jest.fn(),
    consultarHorariosPropios: jest.fn(),
    registrarDesenlace: jest.fn(),
    consultarHistorialPaciente: jest.fn()
}));

const notasService = require('../../services/profesional/src/servicios/notas_servicio');
const notasRepositorio = require('../../services/profesional/src/repositorios/notas_repos');
const miagendaService = require('../../services/profesional/src/servicios/miagenda_servicio');
const miagendaRepositorio = require('../../services/profesional/src/repositorios/miagenda_repos');

describe('Pruebas unitarias de notas clínicas y agenda del profesional', () => {
    beforeEach(() => {
        jest.clearAllMocks();
    });

    // --- NOTAS CLÍNICAS ---
    test('1. Crear nota clínica válida aplicando trim al contenido', async () => {
        const esperada = { notaId: 1, contenido: 'Paciente estable' };
        notasRepositorio.crearNota.mockResolvedValue(esperada);

        const res = await notasService.crearNota('15', '  Paciente estable  ', 1, 4);

        expect(res).toEqual({ nota: esperada });
        expect(notasRepositorio.crearNota).toHaveBeenCalledWith(15, 'Paciente estable', 1, 4);
    });

    test('2. Rechazar creación de nota con ID de cita cero', async () => {
        const res = await notasService.crearNota('0', 'Contenido', 1, 4);
        expect(res).toEqual({ error: 'El ID de la cita debe ser un entero positivo.', status: 400 });
        expect(notasRepositorio.crearNota).not.toHaveBeenCalled();
    });

    test('3. Rechazar creación de nota con ID de cita negativo', async () => {
        const res = await notasService.crearNota('-5', 'Contenido', 1, 4);
        expect(res.status).toBe(400);
    });

    test('4. Rechazar creación de nota con ID de cita texto', async () => {
        const res = await notasService.crearNota('abc', 'Contenido', 1, 4);
        expect(res.status).toBe(400);
    });

    test('5. Rechazar creación de nota con contenido vacío', async () => {
        const res = await notasService.crearNota('15', '   ', 1, 4);
        expect(res).toEqual({ error: 'El contenido de la nota clínica es obligatorio.', status: 400 });
    });

    test('6. Rechazar creación de nota con contenido nulo', async () => {
        const res = await notasService.crearNota('15', null, 1, 4);
        expect(res.status).toBe(400);
    });

    test('7. Consultar nota clínica con ID válido', async () => {
        const esperada = { notaId: 1, contenido: 'Control anual' };
        notasRepositorio.consultarNota.mockResolvedValue(esperada);

        const res = await notasService.consultarNota('22', 1, 4);

        expect(res).toEqual({ nota: esperada });
        expect(notasRepositorio.consultarNota).toHaveBeenCalledWith(22, 1, 4);
    });

    test('8. Rechazar consulta de nota con ID inválido', async () => {
        const res = await notasService.consultarNota('0', 1, 4);
        expect(res).toEqual({ error: 'El ID de la cita debe ser un entero positivo.', status: 400 });
    });

    test('9. Actualizar nota clínica con datos válidos', async () => {
        const actualizada = { notaId: 8, contenido: 'Diagnóstico actualizado' };
        notasRepositorio.actualizarNota.mockResolvedValue(actualizada);

        const res = await notasService.actualizarNota('8', ' Diagnóstico actualizado ', 1, 4);

        expect(res).toEqual({ nota: actualizada });
        expect(notasRepositorio.actualizarNota).toHaveBeenCalledWith(8, 'Diagnóstico actualizado', 1, 4);
    });

    test('10. Rechazar actualización de nota con ID de nota inválido', async () => {
        const res = await notasService.actualizarNota('xyz', 'Texto', 1, 4);
        expect(res).toEqual({ error: 'El ID de la nota clínica debe ser un entero positivo.', status: 400 });
    });

    test('11. Rechazar actualización de nota con contenido vacío', async () => {
        const res = await notasService.actualizarNota('8', '', 1, 4);
        expect(res).toEqual({ error: 'El contenido de la nota clínica es obligatorio.', status: 400 });
    });

    // --- MI AGENDA ---
    test('12. Consultar agenda propia con fecha YYYY-MM-DD válida', async () => {
        const citas = [{ appointmentId: 101 }];
        miagendaRepositorio.consultarAgendaPropia.mockResolvedValue(citas);

        const res = await miagendaService.consultarAgendaPropia(1, 4, '2026-12-09');

        expect(res).toEqual({ agenda: citas });
        expect(miagendaRepositorio.consultarAgendaPropia).toHaveBeenCalledWith(1, 4, '2026-12-09');
    });

    test('13. Rechazar consulta de agenda con formato de fecha inválido', async () => {
        const res = await miagendaService.consultarAgendaPropia(1, 4, '09-12-2026');
        expect(res).toEqual({ error: 'La fecha debe tener formato válido YYYY-MM-DD.', status: 400 });
    });

    test('14. Rechazar consulta de agenda con fecha inexistente (2026-02-31)', async () => {
        const res = await miagendaService.consultarAgendaPropia(1, 4, '2026-02-31');
        expect(res.status).toBe(400);
    });

    test('15. Rechazar consulta de agenda con fecha nula', async () => {
        const res = await miagendaService.consultarAgendaPropia(1, 4, null);
        expect(res.status).toBe(400);
    });

    test('16. Consultar horarios propios del profesional', async () => {
        const horarios = [{ dia: 1, inicio: '08:00', fin: '12:00' }];
        miagendaRepositorio.consultarHorariosPropios.mockResolvedValue(horarios);

        const res = await miagendaService.consultarHorariosPropios(1, 4);

        expect(res).toEqual({ horarios });
        expect(miagendaRepositorio.consultarHorariosPropios).toHaveBeenCalledWith(1, 4);
    });

    test('17. Registrar desenlace como "atendida" (string y código 2)', async () => {
        miagendaRepositorio.registrarDesenlace.mockResolvedValue({ appointmentId: 50, estado: 'atendida' });

        const r1 = await miagendaService.registrarDesenlace('50', 'atendida', 1, 4);
        const r2 = await miagendaService.registrarDesenlace('50', 2, 1, 4);

        expect(r1.cita.estado).toBe('atendida');
        expect(r2.cita.estado).toBe('atendida');
        expect(miagendaRepositorio.registrarDesenlace).toHaveBeenNthCalledWith(1, 50, 2, 1, 4);
        expect(miagendaRepositorio.registrarDesenlace).toHaveBeenNthCalledWith(2, 50, 2, 1, 4);
    });

    test('18. Registrar desenlace como "ausente" (string y código 3)', async () => {
        miagendaRepositorio.registrarDesenlace.mockResolvedValue({ appointmentId: 51, estado: 'ausente' });

        const r1 = await miagendaService.registrarDesenlace('51', 'ausente', 1, 4);
        const r2 = await miagendaService.registrarDesenlace('51', 3, 1, 4);

        expect(r1.cita.estado).toBe('ausente');
        expect(r2.cita.estado).toBe('ausente');
        expect(miagendaRepositorio.registrarDesenlace).toHaveBeenNthCalledWith(1, 51, 3, 1, 4);
        expect(miagendaRepositorio.registrarDesenlace).toHaveBeenNthCalledWith(2, 51, 3, 1, 4);
    });

    test('19. Rechazar desenlace con estado inválido ("cancelada" o 4)', async () => {
        const res = await miagendaService.registrarDesenlace('50', 'cancelada', 1, 4);
        expect(res).toEqual({ error: 'El estado debe ser "atendida" (2) o "ausente" (3).', status: 400 });
        expect(miagendaRepositorio.registrarDesenlace).not.toHaveBeenCalled();
    });

    test('20. Rechazar desenlace con ID de cita inválido', async () => {
        const res = await miagendaService.registrarDesenlace('0', 'atendida', 1, 4);
        expect(res).toEqual({ error: 'El ID de la cita debe ser un entero positivo.', status: 400 });
    });

    test('21. Consultar historial clínico del paciente con ID válido', async () => {
        const hist = [{ appointmentId: 10 }, { appointmentId: 11 }];
        miagendaRepositorio.consultarHistorialPaciente.mockResolvedValue(hist);

        const res = await miagendaService.consultarHistorialPaciente('7', 1, 4);

        expect(res).toEqual({ historial: hist });
        expect(miagendaRepositorio.consultarHistorialPaciente).toHaveBeenCalledWith(7, 1, 4);
    });

    test('22. Rechazar historial de paciente con ID inválido', async () => {
        const res = await miagendaService.consultarHistorialPaciente('-2', 1, 4);
        expect(res).toEqual({ error: 'El ID del paciente debe ser un entero positivo.', status: 400 });
    });
});
