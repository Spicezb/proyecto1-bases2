jest.mock('../../services/admin-clinica/src/repositorios/usuarios_repos', () => ({
    crearUsuario: jest.fn(),
    cambiarRolUsuario: jest.fn(),
    desactivarUsuario: jest.fn(),
    obtenerUsuarios: jest.fn()
}));

const usuariosService = require('../../services/admin-clinica/src/servicios/usuarios_servicio');
const usuariosRepositorio = require('../../services/admin-clinica/src/repositorios/usuarios_repos');

describe('Pruebas unitarias del servicio de usuarios', () => {
    beforeEach(() => {
        jest.clearAllMocks();
    });

    const datosValidos = {
        providerId: 'nuevo-usuario',
        roleId: 3,
        identificacion: '123456789',
        nombre: 'Juan',
        apellido: 'Pérez',
        email: 'juan@test.com',
        telefono: '88887777'
    };

    test('1. Crear usuario correctamente', async () => {
        const usuario = { userId: 10, nombre: 'Juan' };
        usuariosRepositorio.crearUsuario.mockResolvedValue(usuario);

        const resultado = await usuariosService.crearUsuario(
            datosValidos, 1, 5
        );

        expect(resultado).toEqual({ usuario });
        expect(usuariosRepositorio.crearUsuario).toHaveBeenCalledWith(
            datosValidos, 1, 5
        );
    });

    test('2. Rechazar la creación con datos inválidos', async () => {
        const resultado = await usuariosService.crearUsuario(
            { ...datosValidos, providerId: ' ' }, 1, 5
        );

        expect(resultado).toEqual({
            error: 'El providerId (Keycloak username) es obligatorio.',
            status: 400
        });
        expect(usuariosRepositorio.crearUsuario).not.toHaveBeenCalled();
    });

    test('3. Cambiar el rol correctamente', async () => {
        const usuario = { userId: 10, roleId: 4 };
        usuariosRepositorio.cambiarRolUsuario.mockResolvedValue(usuario);

        const resultado = await usuariosService.cambiarRolUsuario(
            '10', '4', 1, 5
        );

        expect(resultado).toEqual({ usuario });
        expect(usuariosRepositorio.cambiarRolUsuario).toHaveBeenCalledWith(
            10, 4, 1, 5
        );
    });

    test('4. Rechazar un cambio de rol con datos inválidos', async () => {
        const resultado = await usuariosService.cambiarRolUsuario(
            'abc', 8, 1, 5
        );

        expect(resultado).toEqual({
            error: 'El ID de usuario debe ser un entero positivo.',
            status: 400
        });
        expect(usuariosRepositorio.cambiarRolUsuario).not.toHaveBeenCalled();
    });

    test('5. Desactivar usuario correctamente', async () => {
        const respuesta = { desactivado: true };
        usuariosRepositorio.desactivarUsuario.mockResolvedValue(respuesta);

        const resultado = await usuariosService.desactivarUsuario(
            '10', 1, 5
        );

        expect(resultado).toEqual({ resultado: respuesta });
        expect(usuariosRepositorio.desactivarUsuario).toHaveBeenCalledWith(
            10, 1, 5
        );
    });

    test('6. Rechazar la desactivación con un ID inválido', async () => {
        const resultado = await usuariosService.desactivarUsuario(
            '0', 1, 5
        );

        expect(resultado).toEqual({
            error: 'El ID de usuario debe ser un entero positivo.',
            status: 400
        });
        expect(usuariosRepositorio.desactivarUsuario).not.toHaveBeenCalled();
    });

    test('7. Obtener usuarios correctamente', async () => {
        const usuarios = [{ userId: 10 }, { userId: 11 }];
        usuariosRepositorio.obtenerUsuarios.mockResolvedValue(usuarios);

        const resultado = await usuariosService.obtenerUsuarios(1, 5);

        expect(resultado).toEqual({ usuarios });
        expect(usuariosRepositorio.obtenerUsuarios).toHaveBeenCalledWith(1, 5);
    });

    test('8. Rechazar creación con roleId fuera del rango permitido (1 o 9)', async () => {
        const r1 = await usuariosService.crearUsuario({ ...datosValidos, roleId: 1 }, 1, 5);
        const r9 = await usuariosService.crearUsuario({ ...datosValidos, roleId: 9 }, 1, 5);
        expect(r1.status).toBe(400);
        expect(r9.status).toBe(400);
    });

    test('9. Rechazar identificación vacía o mayor a 12 caracteres', async () => {
        const rVacia = await usuariosService.crearUsuario({ ...datosValidos, identificacion: '' }, 1, 5);
        const rLarga = await usuariosService.crearUsuario({ ...datosValidos, identificacion: '1'.repeat(13) }, 1, 5);
        expect(rVacia.status).toBe(400);
        expect(rLarga.status).toBe(400);
    });

    test('10. Rechazar nombre vacío o mayor a 25 caracteres', async () => {
        const rVacio = await usuariosService.crearUsuario({ ...datosValidos, nombre: '  ' }, 1, 5);
        const rLargo = await usuariosService.crearUsuario({ ...datosValidos, nombre: 'A'.repeat(26) }, 1, 5);
        expect(rVacio.status).toBe(400);
        expect(rLargo.status).toBe(400);
    });

    test('11. Rechazar apellido vacío o mayor a 25 caracteres', async () => {
        const rVacio = await usuariosService.crearUsuario({ ...datosValidos, apellido: '' }, 1, 5);
        const rLargo = await usuariosService.crearUsuario({ ...datosValidos, apellido: 'B'.repeat(26) }, 1, 5);
        expect(rVacio.status).toBe(400);
        expect(rLargo.status).toBe(400);
    });

    test('12. Rechazar email vacío o mayor a 100 caracteres', async () => {
        const rVacio = await usuariosService.crearUsuario({ ...datosValidos, email: ' ' }, 1, 5);
        const rLargo = await usuariosService.crearUsuario({ ...datosValidos, email: `${'x'.repeat(95)}@a.com` }, 1, 5);
        expect(rVacio.status).toBe(400);
        expect(rLargo.status).toBe(400);
    });

    test('13. Crear usuario sin teléfono asigna null automáticamente', async () => {
        usuariosRepositorio.crearUsuario.mockResolvedValue({ userId: 20 });
        await usuariosService.crearUsuario({ ...datosValidos, telefono: undefined }, 1, 5);
        expect(usuariosRepositorio.crearUsuario).toHaveBeenCalledWith(
            expect.objectContaining({ telefono: null }),
            1,
            5
        );
    });

    test('14. Rechazar cambio de rol con nuevo roleId inválido (1 o 5)', async () => {
        const r1 = await usuariosService.cambiarRolUsuario('10', 1, 1, 5);
        const r5 = await usuariosService.cambiarRolUsuario('10', 5, 1, 5);
        expect(r1.status).toBe(400);
        expect(r5.status).toBe(400);
        expect(usuariosRepositorio.cambiarRolUsuario).not.toHaveBeenCalled();
    });

    test('15. Rechazar desactivación con ID negativo o texto', async () => {
        const rNeg = await usuariosService.desactivarUsuario('-1', 1, 5);
        const rTxt = await usuariosService.desactivarUsuario('abc', 1, 5);
        expect(rNeg.status).toBe(400);
        expect(rTxt.status).toBe(400);
    });

    test('16. Sanitizar espacios en blanco al crear usuario', async () => {
        usuariosRepositorio.crearUsuario.mockResolvedValue({ userId: 30 });
        await usuariosService.crearUsuario(
            { ...datosValidos, providerId: ' usr-1 ', nombre: ' Ana ', apellido: ' Solís ', email: ' a@b.com ' },
            1,
            5
        );
        expect(usuariosRepositorio.crearUsuario).toHaveBeenCalledWith(
            expect.objectContaining({ providerId: 'usr-1', nombre: 'Ana', apellido: 'Solís', email: 'a@b.com' }),
            1,
            5
        );
    });

    test('17. Rechazar creación cuando datos es null', async () => {
        const res = await usuariosService.crearUsuario(null, 1, 5);
        expect(res.status).toBe(400);
    });
});
