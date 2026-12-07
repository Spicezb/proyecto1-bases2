jest.mock('../../services/admin-clinica/src/repositorios/auditoria_repos', () => ({
    consultarLogs: jest.fn()
}));

const auditoriaService = require('../../services/admin-clinica/src/servicios/auditoria_servicio');
const auditoriaRepositorio = require('../../services/admin-clinica/src/repositorios/auditoria_repos');

const { autorizarRoles: rolesPlataforma } = require('../../services/admin-plataforma/src/middlewares/roles');
const { autorizarRoles: rolesClinica } = require('../../services/admin-clinica/src/middlewares/roles');
const { autorizarRoles: rolesRecepcion } = require('../../services/recepcion/src/middlewares/roles');
const { autorizarRoles: rolesProfesional } = require('../../services/profesional/src/middlewares/roles');

function mockRes() {
    const res = {};
    res.status = jest.fn().mockReturnValue(res);
    res.json = jest.fn().mockReturnValue(res);
    return res;
}

describe('Pruebas unitarias de auditoría y middlewares de autorización RBAC', () => {
    beforeEach(() => {
        jest.clearAllMocks();
    });

    // --- AUDITORÍA ---
    test('1. Consultar logs sin filtros pasa todos los campos como null', async () => {
        const logs = [{ auditlogid: 1 }];
        auditoriaRepositorio.consultarLogs.mockResolvedValue(logs);

        const res = await auditoriaService.consultarLogs(1, 2, {});

        expect(res).toEqual({ logs });
        expect(auditoriaRepositorio.consultarLogs).toHaveBeenCalledWith(1, 2, {
            personaId: null,
            pacienteId: null,
            fechaInicio: null,
            fechaFin: null
        });
    });

    test('2. Consultar logs con queryFiltros undefined no falla', async () => {
        auditoriaRepositorio.consultarLogs.mockResolvedValue([]);

        const res = await auditoriaService.consultarLogs(1, 2, undefined);

        expect(res).toEqual({ logs: [] });
        expect(auditoriaRepositorio.consultarLogs).toHaveBeenCalledWith(1, 2, {
            personaId: null,
            pacienteId: null,
            fechaInicio: null,
            fechaFin: null
        });
    });

    test('3. Consultar logs convierte personaId y pacienteId a Number', async () => {
        auditoriaRepositorio.consultarLogs.mockResolvedValue([{ auditlogid: 9 }]);

        const res = await auditoriaService.consultarLogs(1, 2, {
            personaId: '12',
            pacienteId: '34',
            fechaInicio: '2026-10-01T00:00:00Z',
            fechaFin: '2026-10-31T23:59:59Z'
        });

        expect(res).toEqual({ logs: [{ auditlogid: 9 }] });
        expect(auditoriaRepositorio.consultarLogs).toHaveBeenCalledWith(1, 2, {
            personaId: 12,
            pacienteId: 34,
            fechaInicio: '2026-10-01T00:00:00Z',
            fechaFin: '2026-10-31T23:59:59Z'
        });
    });

    test('4. Consultar logs solo con filtro de pacienteId', async () => {
        auditoriaRepositorio.consultarLogs.mockResolvedValue([]);
        await auditoriaService.consultarLogs(2, 5, { pacienteId: '77' });

        expect(auditoriaRepositorio.consultarLogs).toHaveBeenCalledWith(2, 5, {
            personaId: null,
            pacienteId: 77,
            fechaInicio: null,
            fechaFin: null
        });
    });

    test('5. Consultar logs solo con rango de fechas', async () => {
        auditoriaRepositorio.consultarLogs.mockResolvedValue([]);
        await auditoriaService.consultarLogs(1, 2, { fechaInicio: '2026-01-01', fechaFin: '2026-12-31' });

        expect(auditoriaRepositorio.consultarLogs).toHaveBeenCalledWith(1, 2, {
            personaId: null,
            pacienteId: null,
            fechaInicio: '2026-01-01',
            fechaFin: '2026-12-31'
        });
    });

    // --- MIDDLEWARES RBAC (LOS 4 MICROSERVICIOS) ---
    const serviciosRoles = [
        ['admin-plataforma', rolesPlataforma, 'administrador de plataforma'],
        ['admin-clinica', rolesClinica, 'administrador de clínica'],
        ['recepcion', rolesRecepcion, 'recepción'],
        ['profesional', rolesProfesional, 'profesional de salud']
    ];

    test.each(serviciosRoles)(
        'RBAC [%s]: devuelve 401 si req.user no existe',
        (_nombre, autorizarRoles, rolPermitido) => {
            const mw = autorizarRoles([rolPermitido]);
            const req = {};
            const res = mockRes();
            const next = jest.fn();

            mw(req, res, next);

            expect(res.status).toHaveBeenCalledWith(401);
            expect(next).not.toHaveBeenCalled();
        }
    );

    test.each(serviciosRoles)(
        'RBAC [%s]: devuelve 403 si el rol del usuario no está autorizado',
        (_nombre, autorizarRoles, rolPermitido) => {
            const mw = autorizarRoles([rolPermitido]);
            const req = { user: { roleName: 'rol_intruso' } };
            const res = mockRes();
            const next = jest.fn();

            mw(req, res, next);

            expect(res.status).toHaveBeenCalledWith(403);
            expect(next).not.toHaveBeenCalled();
        }
    );

    test.each(serviciosRoles)(
        'RBAC [%s]: invoca next() cuando el rol está autorizado',
        (_nombre, autorizarRoles, rolPermitido) => {
            const mw = autorizarRoles([rolPermitido]);
            const req = { user: { roleName: rolPermitido } };
            const res = mockRes();
            const next = jest.fn();

            mw(req, res, next);

            expect(next).toHaveBeenCalledTimes(1);
            expect(res.status).not.toHaveBeenCalled();
        }
    );

    test('18. RBAC con múltiples roles permitidos acepta cualquiera de la lista', () => {
        const mw = rolesRecepcion(['recepción', 'administrador de clínica']);
        const res = mockRes();
        const next = jest.fn();

        mw({ user: { roleName: 'administrador de clínica' } }, res, next);
        expect(next).toHaveBeenCalledTimes(1);
    });
});
