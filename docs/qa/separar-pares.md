# Como separar os pares reais

[Contrato da recepção](referencias.md) · [Mapa de estilo](../features/F40.md) · [Prova cega](../features/F41.md) · [Ferramentas](ferramentas.md)

Guia para a pessoa responsável. Este guia não autoriza a coleta: cada ensaio precisa da permissão descrita abaixo antes de qualquer foto ser lida.

## 1. Escolher os ensaios

Um **par** é a foto como saiu da câmera e a final entregue da mesma tomada. O que conta para as conclusões é o número de **ensaios**, não de fotos: 300 fotos de um ensaio valem como um ensaio.

| Uso | Partição | Quantos, por tipo de trabalho |
|---|---|---|
| Descobrir o estilo e propor regras | `desenvolvimento` | 3 ou mais; com 1 o mapa só mostra resultado exploratório |
| Conferir as regras antes de congelar | `calibracao` | 1 ou mais, se houver |
| Prova cega | `reserva_cega` | 3 no mínimo; prefira 5 ou mais, porque com 3 o acaso ainda pode parecer ganho |

Para um tipo de trabalho são, portanto, pelo menos 6 ensaios. Se houver menos, reserve primeiro os 3 da prova e aceite um mapa exploratório, ou escolha só um tipo de trabalho para começar.

**O que reservar para a prova**

- Ensaios inteiros que ninguém usou para ajustar o programa. Os 23 pares já analisados são de `desenvolvimento`, sempre.
- Separe antes de olhar as fotos com atenção, de preferência por sorteio entre os do mesmo tipo.
- Inclua as situações raras do dia a dia, como contraluz e refletor colorido. A prova barra a receita que piora uma delas.
- Dias, clientes e locais diferentes. Dois arquivos do mesmo evento são um ensaio só.
- A escolha é definitiva. Ensaio aberto em uma prova não serve para outra.

De 20 a 40 pares por ensaio bastam. Uma rajada conta como uma foto só: escolha momentos diferentes. O mapa só propõe algo com dois ensaios de três momentos ou mais, e só diz que um ajuste acompanha a luz com oito ou mais em cada ensaio. Na prova, cada foto é avaliada em até três versões: 3 ensaios de 20 fotos são até 180 avaliações.

## 2. Montar as pastas

Copie as fotos para uma pasta nova, fora do repositório e fora de pasta sincronizada com a nuvem. Não mova nem edite os originais.

```text
pares/
  e001/antes/   NEF ou JPG da câmera, ou os dois
  e001/finais/  JPG entregue
  e101/antes/
  e101/finais/
```

- Use nomes neutros nas pastas: `e001` em diante para descobrir, `e101` em diante para a prova. Nada de nome de cliente.
- Mantenha os nomes dos arquivos. Não escreva nada dentro das fotos.
- Final em JPG, na maior qualidade que houver e com perfil de cor. Sem perfil, o par fica pendente.
- Final sem moldura nem marca d'água. Corte é aceito. Foto girada ou com retoque grande costuma sair como não comparável, o que é melhor que uma medida errada.
- NEF com JPG da mesma tomada é um par só. Havendo os dois, a ferramenta usa o JPG, como o programa.

## 3. Confirmar os vínculos

O **manifesto** diz qual final corresponde a qual original. Nome parecido é só sugestão: confira todos, sobretudo em rajadas e quando houver mais de uma final da mesma foto. Escolha uma. Só depois marque `correspondencias_confirmadas: true`. O formato está em [Manifesto](referencias.md#manifesto-utf-8-versão-1).

Hoje o manifesto é escrito por um script local a partir das pastas. Essa etapa ainda não tem ferramenta pronta; está nas pendências do [L10](../agentic/lotes/L10.md).

## 4. Dar as permissões

Por ensaio, com data. **Decida todas de uma vez**: a ferramenta recusa mudar a permissão de um ensaio já recebido.

| Finalidade | Desenvolvimento | Calibração | Reserva cega |
|---|---|---|---|
| `receber`, `manter`, `inspecionar`, `medir` | sim | sim | sim |
| `calibrar` (criar regras a partir dele) | sim | sim | nunca |
| `copiar_trabalho` (gerar as três versões) | não | não | sim |
| `descartar` (apagar as cópias se revogar) | recomendado | recomendado | recomendado |

Sem `descartar`, revogar bloqueia o uso, mas as cópias continuam no disco. Cópias feitas fora da pasta privada não são apagadas pela ferramenta. Fotos de clientes, e de crianças em especial, pedem que você tenha o direito de usá-las para isso.

## 5. Escrever os rótulos

Um arquivo só, fora do repositório, sem nome de ninguém:

```json
{"version": 1, "ensaios": {
  "e001": {"trabalho": "palco", "ambiente": "interna", "luz": ["refletor_colorido"], "incertos": []},
  "e101": {"trabalho": "festa", "ambiente": "interna", "luz": ["flash"],
           "pares": {"p007": {"luz": ["contraluz"]}}}
}}
```

- **Trabalho:** `gestante`, `retrato`, `palco`, `padel`, `festa`, `outro`, `desconhecido`.
- **Ambiente:** `externa`, `interna`, `estudio`, `quadra`, `misto`, `desconhecido`.
- **Luz**, uma ou mais: `sol`, `sombra`, `contraluz`, `flash`, `refletor_colorido`, `baixa_luz`.
- Em dúvida, deixe `desconhecido` ou ponha o campo em `incertos`. Rótulo errado estraga a conclusão; rótulo ausente só a deixa exploratória.
- Rotule a prova olhando só o original, nunca a final.

O mapa lista as fotos sem luz marcada e sugere uma. A sugestão só vale se você copiar para o arquivo.

## 6. Conferir antes de começar

- [ ] O L09 já foi integrado. A prova congela a versão do motor e recusa outra.
- [ ] A pasta privada de destino é nova, fora do repositório e da nuvem.
- [ ] Nenhuma foto aparece em dois ensaios.
- [ ] Os ensaios da prova estão em `reserva_cega` e ninguém ajustou nada com eles.
- [ ] As permissões estão completas.
- [ ] Um teste com 5 pares de um ensaio de desenvolvimento, com NEF, funcionou.

Depois: receber, medir, mapear e propor as regras com os ensaios de desenvolvimento. Só então congelar e abrir a prova. Os comandos estão em [ferramentas](ferramentas.md).
