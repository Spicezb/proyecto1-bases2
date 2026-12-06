
jest.mock('../../services/admin-plataforma/src/repositorios/clinicas_repos', () => ({
    crearClinica: jest.fn(),
    obtenerClinicas: jest.fn()
}));

const clinicasService = require('../../services/admin-plataforma/src/servicios/clinicas_servicio');
const clinicasRepositorio = require('../../services/admin-plataforma/src/repositorios/clinicas_repos');

describe('Pruebas unitarias del servicio de clínicas', () => {
    beforeEach(() => {
        jest.clearAllMocks();
    });

    const datosValidos = {
        nombre: ' Clínica Central ',
        adminProviderId: ' admin-central ',
        adminIdentificacion: '123456789',
        adminNombre: ' Ana ',
        adminApellido: ' Solís ',
        adminEmail: ' ana@test.com '
    };

    test('1. Crear clínica correctamente', async () => {
        const clinica = { clinicId: 1, nombre: 'Clínica Central' };

        clinicasRepositorio.crearClinica.mockResolvedValue(clinica);

        const resultado = await clinicasService.crearClinica(datosValidos, 5);

        expect(resultado).toEqual({ clinica });

        expect(clinicasRepositorio.crearClinica).toHaveBeenCalledWith(
            {
                nombre: 'Clínica Central',
                zonaHoraria: 'America/Costa_Rica',
                adminProviderId: 'admin-central',
                adminIdentificacion: '123456789',
                adminNombre: 'Ana',
                adminApellido: 'Solís',
                adminEmail: 'ana@test.com',
                adminTelefono: null
            },
            5
        );
    });

    test('2. Rechazar creación con datos inválidos', async () => {
        const resultado = await clinicasService.crearClinica(
            { ...datosValidos, nombre: ' ' },
            5
        );

        expect(resultado).toEqual({
            error: 'El nombre de la clínica es obligatorio y debe tener máximo 100 caracteres.',
            status: 400
        });

        expect(clinicasRepositorio.crearClinica).not.toHaveBeenCalled();
    });

    test('3. Obtener clínicas correctamente', async () => {
        const clinicas = [
            { clinicId: 1, nombre: 'Clínica Central' },
            { clinicId: 2, nombre: 'Clínica Este' }
        ];

        clinicasRepositorio.obtenerClinicas.mockResolvedValue(clinicas);

        const resultado = await clinicasService.obtenerClinicas();

        expect(resultado).toEqual({ clinicas });
        expect(clinicasRepositorio.obtenerClinicas).toHaveBeenCalledTimes(1);
    });

    test('4. Rechazar nombre de clínica mayor a 100 caracteres', async () => {
        const res = await clinicasService.crearClinica({ ...datosValidos, nombre: 'C'.repeat(101) }, 5);
        expect(res.status).toBe(400);
    });

    test('5. Rechazar adminProviderId vacío', async () => {
        const res = await clinicasService.crearClinica({ ...datosValidos, adminProviderId: '  ' }, 5);
        expect(res.status).toBe(400);
    });

    test('6. Rechazar adminIdentificacion vacía o mayor a 12 caracteres', async () => {
        const r1 = await clinicasService.crearClinica({ ...datosValidos, adminIdentificacion: '' }, 5);
        const r2 = await clinicasService.crearClinica({ ...datosValidos, adminIdentificacion: '9'.repeat(13) }, 5);
        expect(r1.status).toBe(400);
        expect(r2.status).toBe(400);
    });

    test('7. Rechazar adminNombre vacío o mayor a 25 caracteres', async () => {
        const r1 = await clinicasService.crearClinica({ ...datosValidos, adminNombre: '' }, 5);
        const r2 = await clinicasService.crearClinica({ ...datosValidos, adminNombre: 'N'.repeat(26) }, 5);
        expect(r1.status).toBe(400);
        expect(r2.status).toBe(400);
    });

    test('8. Rechazar adminApellido vacío o mayor a 25 caracteres', async () => {
        const r1 = await clinicasService.crearClinica({ ...datosValidos, adminApellido: '' }, 5);
        const r2 = await clinicasService.crearClinica({ ...datosValidos, adminApellido: 'P'.repeat(26) }, 5);
        expect(r1.status).toBe(400);
        expect(r2.status).toBe(400);
    });

    test('9. Rechazar adminEmail vacío', async () => {
        const res = await clinicasService.crearClinica({ ...datosValidos, adminEmail: ' ' }, 5);
        expect(res.status).toBe(400);
    });

    test('10. Aceptar zonaHoraria y adminTelefono personalizados', async () => {
        clinicasRepositorio.crearClinica.mockResolvedValue({ clinicId: 9 });
        await clinicasService.crearClinica(
            { ...datosValidos, zonaHoraria: 'America/Mexico_City', adminTelefono: ' 88889999 ' },
            5
        );
        expect(clinicasRepositorio.crearClinica).toHaveBeenCalledWith(
            expect.objectContaining({ zonaHoraria: 'America/Mexico_City', adminTelefono: '88889999' }),
            5
        );
    });

    test('11. Rechazar creación cuando datos es null', async () => {
        const res = await clinicasService.crearClinica(null, 5);
        expect(res.status).toBe(400);
    });
});
