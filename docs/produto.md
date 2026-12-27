# Fotolote: o que faz e o que não pode quebrar

Leitura de entrada para executores (26/12/2026). Fichas e [decisões](DECISIONS.md) só por ID, quando precisar; estados no [índice](INDEX.md); código no [mapa](arquitetura.md).

**Objetivo:** reduzir os minutos ativos de uma fotógrafa até um ensaio entregue. Usuária sem perfil técnico, habituada a Lightroom; Windows 11; Nikon NEF + JPG/MPO de pasta já copiada do cartão. O ganho de tempo ainda não foi medido. Último lote: [L18](agentic/lotes/L18.md). O próximo está no [roadmap](roadmap.md), sem autorização para desenvolver.

## O que o programa faz hoje

| Área | Comportamento | Fichas | Módulos em `fotolote/` |
|---|---|---|---|
| Abrir | Lista "Seus ensaios"; pasta ou fotos escolhidas; par NEF+JPG vira uma foto; andamento e Parar; rostos achados e guardados, sem mudar a luz | F01, F28, F32, F33, F77 | `inventory`, `opening`, `selection`, `folderpicker`, `alerts`, `session` |
| Editar sozinho | Proposta pela luz do assunto, suavizada no grupo, proteção de estouro; "Refazer" só nas não tocadas | F04, F21, F22 | `features`, `tone`, `autoadjust` |
| Editar à mão | 3 etapas (Fotos, Editar, Gravar); grade e bancada; Modelos, Luz (com Contraste e luz pelo rosto com um clique), Cor (Calor, Matiz, Vibração e conta-gotas de branco), Detalhe, Corte (abre em 3:2; endireitar traçando uma linha); gravação automática; Desfazer; antes/depois e 100%; ajuste por tecla e repetir a anterior (V) | F23, F25, F26, F29, F30, F37, F52, F56, F58, F68 | `preview`, `presets`, `geometry`, `detail`, `static/` |
| Escolher | "Não gravar (X)", que avança à próxima; escolha inteira por teclado; fotos parecidas preparadas ao abrir, com sugestão só quando há diferença clara; na comparação, Z abre as duas fotos no maior rosto, R passa ao próximo e o clique abre em qualquer ponto; "Falhas de leitura" | F11, F26, F35, F59, F79 | `stacks`, `closeup`, `session` |
| Grupos e massa | Grupos de luz, dividir, juntar parecidos com prévia; aplicar ao grupo, seleção ou todas (copiar ou adaptar); somar a mesma mudança às marcadas; igualar luz e calor de uma rajada que piscou; pôr na ordem fotos de câmeras com relógios diferentes | F03, F25, F31, F36, F52, F54, F66 | `groups`, `regroup`, `even` |
| Modelos dela | Salvar o que mudou na foto, mudar nome, atualizar e apagar; modelo e igualar não viram exemplo do aprendizado (falta o caminho "aplicar ao grupo") | F10, F76 | `presets`, `session` |
| Aprender | Aprende correções em 6 controles, só ativa com prova; oferta no ensaio aberto | F09 | `learning`, `learnstore`, `learner` |
| Gravar | Toda legível não excluída; até 4 destinos (Pen Drive, Banlek, Prova, Impressão); fila; pausa e retomada | F06, F12, F13 | `export`, `queue`, `power` |
| Biblioteca | Continuar, localizar pasta, copiar e restaurar ajustes, liberar prévias, diagnóstico | F20, F33, F34 | `archive`, `diagnostics`, `applog` |
| Instalar | Instalador Windows, atualização pela Release | F08, F27 | `launcher`, `update`, `selftest`, `frozen` |
| Laboratório | Pares privados, lote retomável, mapa de estilo, prova cega, medida de onde o automático erra | F38–F41, F53 | `photoqa/` |

Fichas antigas descrevem coisas retiradas: aprovação, avisos de qualidade, amostra de 10%, correção em um clique e 4 passos (F26, F35). No código restam rotas e tabelas de aprovação sem uso pela tela; não remover sem ficha.

## Invariantes (quebrar é defeito)

| ID | Regra | Fonte |
|---|---|---|
| I1 | Originais somente leitura; nada é escrito na pasta das fotos | AGENTS, D02, F06 |
| I2 | Nunca sobrescrever saída ou arquivo alheio; regravação cria `_r<rev>` | F06, `export` |
| I3 | Saída sem `os.link` (FAT32/exFAT): temporário exclusivo, validar antes de promover e renomear sem sobrescrever; reserva vazia só onde o sistema não oferece isso e no destino Banlek | F06, D14 |
| I4 | Limpeza só apaga arquivos de nome reservado do programa | F05, F20 |
| I5 | Sem aprovação: grava toda foto legível não excluída | D18, F26 |
| I6 | Sem avisos estéticos, notas ou selos; só Falhas de leitura | F35 |
| I7 | Ação em massa: prévia do alcance, uma transação, um Desfazer, preserva "Só esta foto" (somar inclui, porque mantém o ajuste dela: D53); corte e giro não se copiam | F05, F07, F25, F36 |
| I8 | Receita antiga gera pixels idênticos; novidade é bloco opcional | F07, F29, D26 |
| I9 | `ENGINE_VERSION` não muda sem intenção: entregas voltam a "a gravar" | `export`, D26 |
| I10 | Editar `tone`, `detail`, `geometry`, `color`, `features`, `autoadjust`, `presets` ou `develop` muda a assinatura do QA e invalida prova aberta | D31, `photoqa/engine.py` |
| I11 | Banco no esquema 14: migração com cópia conferida, um único autor por lote; banco mais novo é recusado | `session`, D45 |
| I12 | Servidor só em `127.0.0.1`, token por processo; única rede externa é a atualização pela Release, desligável | D17, `web`, `update` |
| I13 | Sem EXIF completo, caminho ou nome de pessoa em log, erro, diagnóstico ou cópia; o repositório é público; sem telemetria nem upload | AGENTS |
| I14 | Par NEF+JPG usa o JPG; o outro arquivo nem é lido | D20, D-P4 |
| I15 | A primeira edição automática não mexe em Calor, Brancos nem Pretos; sem histórico, o aprendizado não muda nada, e só ativa com prova | `tone.propose`, D42, F09 |
| I16 | Foto é lida e processada fora da trava da sessão; paralelismo por threads | F28, D-P1 |
| I17 | Texto em português simples; sem rolagem de página a partir de 1280×720 | D11, F23, F37 |
| I18 | Sem framework web nem dependência nova sem autorização | D11, [regras](agentic/regras-executor.md) |
| I19 | Fotos reais, commit, push, tag e publicação têm autorizações separadas; tag publicada não se move | AGENTS, [publicar](publicar-versao.md) |
| I20 | Teste sintético não prova aceite visual, Windows, NEF real nem 2 mil fotos; testes só usam fotos sintéticas | AGENTS |

## Falta provar

Aceite visual e de uso com fotos reais na maioria das fichas; roteiro no Windows 11 da [F27](features/F27.md); NEF D7000/D750; 2 mil fotos reais; prova cega real (F41).
