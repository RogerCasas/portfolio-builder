"""Tiny CNMV-shaped XML files for tests (same nesting as the real files, 2 funds)."""


def registro(period="202512"):
    return f"""<?xml version="1.0" encoding="utf-8"?>
<FondRegistro><FechaDatos>{period}</FechaDatos>
 <Entidad><Tipo>FI</Tipo><NumeroRegistro>9</NumeroRegistro><Denominacion>FONDO UNO, FI</Denominacion>
  <ETF>NO</ETF>
  <Compartimento><NumeroCompartimento>0</NumeroCompartimento>
   <DenominacionCompartimento>COMPARTIMENTO 0</DenominacionCompartimento>
   <Clase><NumeroClase>1</NumeroClase><DenominacionClase>CLASE A</DenominacionClase><ISIN>ES0000000001</ISIN></Clase>
   <Clase><NumeroClase>2</NumeroClase><DenominacionClase>CLASE B</DenominacionClase><ISIN>ES0000000002</ISIN></Clase>
  </Compartimento>
  <Gestora><TipoGestora>SGIIC </TipoGestora><DenominacionGestora>GESTORA UNO</DenominacionGestora>
   <GrupoGestora><DenominacionGrupoGestora>GRUPO UNO</DenominacionGrupoGestora></GrupoGestora></Gestora>
  <Depositario><DenominacionDepositario>DEPO</DenominacionDepositario></Depositario>
 </Entidad>
 <Entidad><Tipo>FI</Tipo><NumeroRegistro>32</NumeroRegistro><Denominacion>INDICE EURO, FI</Denominacion>
  <ETF>SI</ETF>
  <Compartimento><NumeroCompartimento>0</NumeroCompartimento>
   <Clase><NumeroClase>1</NumeroClase><ISIN>ES0000000032</ISIN></Clase>
  </Compartimento>
 </Entidad>
</FondRegistro>""".encode()


def mens(period="202512", days=(1, 2, 5, 6, 7, 8), nav0=10.0):
    def cls(isin, nav):
        vl = "".join(f"<VL_Dia{d}>{nav + i * 0.1:.4f}</VL_Dia{d}>" for i, d in enumerate(days))
        last = days[-1]
        return (
            f"<Clase><NumeroClase>1</NumeroClase><ISIN>{isin}</ISIN><VLDiario>{vl}<VL_Dia3></VL_Dia3></VLDiario>"
            f"<ParticipesDiario><Participes_Dia1>5</Participes_Dia1><Participes_Dia{last}>7</Participes_Dia{last}></ParticipesDiario>"
            f"<PatrimonioDiario><Patrimonio_Dia{last}>12000000.5</Patrimonio_Dia{last}></PatrimonioDiario></Clase>"
        )

    return f"""<?xml version="1.0" encoding="utf-8"?>
<FondMens><FechaDatos>{period}</FechaDatos>
 <Entidad><Tipo>FI</Tipo><NumeroRegistro>9</NumeroRegistro>
  <Compartimento><NumeroCompartimento>0</NumeroCompartimento>{cls("ES0000000001", nav0)}{cls("ES0000000002", nav0 * 2)}</Compartimento>
 </Entidad>
</FondMens>""".encode()


def trim(period="202512"):
    return f"""<?xml version="1.0" encoding="utf-8"?>
<FondTrim><FechaDatos>{period}</FechaDatos>
 <Entidad><Tipo>FI</Tipo><NumeroRegistro>9</NumeroRegistro><CodigoDivisaIIC>EUR</CodigoDivisaIIC>
  <Compartimento><NumeroCompartimento>0</NumeroCompartimento><ClaseFondo>Otros</ClaseFondo>
   <VocacionInversora>Renta Fija Euro</VocacionInversora>
   <Clase><NumeroClase>1</NumeroClase><ISIN>ES0000000001</ISIN><CodigoDivisa>EUR</CodigoDivisa>
    <NumeroParticipes>1555</NumeroParticipes><Patrimonio>79517664.00</Patrimonio>
    <ComisionGestion>0.50</ComisionGestion><BaseCalculo_ComisionGestion>Patrimonio</BaseCalculo_ComisionGestion>
    <ComisionDepositario>0.02</ComisionDepositario><ComisionSuscripcionMaxima>0.00</ComisionSuscripcionMaxima>
    <ComisionReembolsoMaxima>1.00</ComisionReembolsoMaxima>
    <Rentabilidad><Rentabilidad_TrimestreActual>0.19</Rentabilidad_TrimestreActual><Rentabilidad_T_1>0.47</Rentabilidad_T_1>
     <Rentabilidad_T_2>1.19</Rentabilidad_T_2><Rentabilidad_T_3>0.30</Rentabilidad_T_3></Rentabilidad>
    <Volatilidad_VL><Volatilidad_TrimestreActual>0.96</Volatilidad_TrimestreActual><Volatilidad_T_1>1.16</Volatilidad_T_1>
     <Volatilidad_T_2>1.51</Volatilidad_T_2><Volatilidad_T_3>2.27</Volatilidad_T_3></Volatilidad_VL>
    <RatioTotalGastos><RatioTotalGastos_TrimestreActual>0.26</RatioTotalGastos_TrimestreActual><RatioTotalGastos_T_1>0.26</RatioTotalGastos_T_1>
     <RatioTotalGastos_T_2>0.26</RatioTotalGastos_T_2><RatioTotalGastos_T_3>0.25</RatioTotalGastos_T_3></RatioTotalGastos>
   </Clase>
  </Compartimento>
 </Entidad>
 <Entidad><Tipo>FI</Tipo><NumeroRegistro>32</NumeroRegistro>
  <Compartimento><NumeroCompartimento>0</NumeroCompartimento><ClaseFondo>Fondo que replica o reproduce un índice</ClaseFondo>
   <Clase><NumeroClase>1</NumeroClase><ISIN>ES0000000032</ISIN><CodigoDivisa>EUR</CodigoDivisa></Clase>
  </Compartimento>
 </Entidad>
</FondTrim>""".encode()
