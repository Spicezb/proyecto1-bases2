# Optimización y comparación de consultas

Para la comparación se eligió utilizar la consulta de las citas por estado, es este caso la mejora fue en respecto a los JOINS y su orden de ejecución, para reducir la cantidad de registros que tienen que pasar por estos.

Esta decisión fue tomada a partir del plan de ejecución, en el que le logró ver que se hacían las operaciones de JOIN antes del agrupamiento, como mejora, se modificó la consulta para realizar una agregación previa sobre la tabla de hechos, agrupando los registros por clínica, fecha de atención, periodo, estado, profesional y servicio. Una vez obtenidos los resultados agrupados, se ejecutan los JOIN con las dimensiones correspondientes.

La consulta original ejecutaba los tres BroadcastHashJoin antes de la agregación, mientras que la optimizada realiza primero los HashAggregate. Los BroadcastHashJoin se mantienen en ambas versiones.

## Mediciones de tiempo de ejecución (3 ejecuciones por consulta)

### Calentamiento y volumen

Es importante aclarar que antes de realizar las mediciones, las consultas fueron realizadas previamente, ya que las primeras ejecuciones tardan un poco más debido a la inicialización de componentes de ejecución, carga de archivos y metadatos, etc.

El volumen de datos utilizado para las consultas fue de 55 registros. Es un volumen pequeño, no obstante las pruebas igualmente permiten identificar una diferencia porcentual y una mejora en el plan de ejecución.

### Consulta original

- ejecución 1: 1.24s
- ejecución 2: 1.04s
- ejecución 3: 1.09s

Promedio = 1.1233

### Consulta optimizada

- ejecución 1: 1.04s
- ejecución 2: 1.00s
- ejecución 3: 1.00s

Promedio = 1.0133

### Diferencia porcentual entre las consultas

(1 - 1.0133/1.1233)*100 = 9.79%

### Interpretación del resultado:

La consulta optimizada es aproximadamente un 9.8% más eficiente que la consulta original, esto tomando en cuenta los datos iniciales, por lo que podría variar con conjuntos más grandes de datos.

La mejora se obtuvo al modificar el orden de las operaciones, realizando inicialmente la agrupación de los registros de la tabla de hechos (fact_citas) y posteriormente los JOIN con las tablas dimensionales.Aunque la diferencia en términos absolutos es relativamente pequeña, los resultados muestran que esta estrategia puede reducir el trabajo realizado durante las operaciones de unión. No obstante, el beneficio podría variar al trabajar con mayores volúmenes de información, por lo que sería conveniente realizar nuevas pruebas con conjuntos de datos más grandes.

### Rango de variación 

La dispersión representa cuánto varían los tiempos entre las distintas ejecuciones de una misma consulta. En este caso para la consulta original, su dispersión fue de hasta 0.2 segundos, mientras que la optimizada fue de .04 segundos.

Esto puede deberse a variaciones normales del entorno, cachés, carga del sistema y otros factores de ejecución. Sin embargo, con solo tres mediciones no podemos afirmar que la variabilidad sea estadísticamente significativa.