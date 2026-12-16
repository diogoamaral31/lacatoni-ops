"""PE-307: vocabulário para separar palavras de um email de encomenda de possíveis nomes de pessoas.
Sem acentos e em minúsculas. `COMUNS`: o que nunca é nome quando vem com maiúscula. `NOMES`: nomes
próprios que se escondem mesmo em minúsculas. Alargar com o que o shadow mostrar."""
from __future__ import annotations

COMUNS = frozenset("""
ola oi bom boa dia tarde noite caro cara caros exmo exma senhor senhora sr sra obrigado obrigada grato grata
agradecido agradecemos agradeco cumprimentos atenciosamente melhores abraco abracos beijinhos saudacoes
desde ja equipa lacatoni clube escola associacao empresa secretaria direcao departamento

as os um uma uns umas do da dos das no na nos nas ao aos com sem por para pelo pela pelos pelas em de
entre sobre sob ate apos antes depois contra que quem qual quais quando quanto quantos quanta quantas onde
como porque pois se nao sim nem ou mas porem contudo todavia entao tambem ainda ja so apenas somente mais
menos muito muita muitos muitas pouco pouca tudo todo toda todos todas nada algo algum alguma alguns algumas
nenhum nenhuma outro outra outros outras mesmo mesma cada qualquer este esta estes estas esse essa esses
essas aquele aquela isto isso aquilo ele ela eles elas eu tu nos vos voces voce me te lhe lhes meu minha
nosso nossa nossos nossas vosso vossa vossos vossas seu sua seus suas afinal agora hoje ontem amanha cedo
tarde logo sempre nunca talvez assim bem mal aqui ali la ca entretanto alias tambem portanto finalmente

ser sou es e somos sao era eram foi foram seja sejam sera serao estar estou esta estamos estao estava
estavam esteja ter tenho tem temos tinha tinham tenha haver ha houve ficar fico fica ficam ficamos fiquem
fazer faco faz fazem fazemos facam querer quero quer queremos querem queria queriamos poder posso pode
podemos podem podiam precisar preciso precisa precisamos precisam gostar gosto gostamos gostariamos
gostaria pretendemos pretendo enviar envio envia enviamos enviem enviado enviada enviados mandar mando
manda mandem mandei segue seguem anexo anexa anexos anexado lista listas confirmar confirmo confirma
confirmamos confirmem confirmado confirmada aprovar aprovo aprova aprovamos aprovem aprovado aprovada
aprovados aprovadas aprovacao avancar avanca avancamos avancem avanco mudar mudo muda mudamos mudem
alterar altero altera alteramos alterem alteracao alteracoes trocar troco troca trocamos troquem
acrescentar acrescento acrescenta acrescentamos acrescentem juntar junta juntem retirar retiro retira
retirem tirar tira tirem remover remove removam corrigir corrijam cancelar cancela cancelem pedir peco
pede pedimos pedido pedidos encomendar encomenda encomendas proposta propostas orcamento orcamentos
entregar entrega entregas entregue prazo prazos preco precos valor valores fatura faturas pagamento
ignorar ignora ignorem marcar marca marquem devolver devolve devolvam responder respondo responde
respondam resposta ligar ligo liga ligamos liguem falar falamos ver vejo vemos vejam receber recebi
recebemos recebam aguardar aguardo aguardamos esperar espero esperamos acho achamos penso pensamos
saber sabem sabemos dizer digo diz dizem levar levo leva levam pagar paga pagam usar usa vai vao vamos
vou ir vir vem venham dar da dao damos deem por poe ponham meter metam escrever escrevam imprimir
imprimam incluir inclui incluam

camisola camisolas polo polos camisa camisas calcao calcoes calca calcas casaco casacos colete coletes
meia meias bone bones saco sacos mochila mochilas fato fatos treino jogo equipamento equipamentos
equipacao equipacoes artigo artigos peca pecas unidade unidades par pares conjunto conjuntos kit kits
manga mangas gola golas emblema emblemas logotipo logo patrocinador patrocinio numero numeros nome nomes
personalizacao personalizacoes costas frente peito lado tecido malha algodao pique molde maquete maquetes
desenho modelo modelos cor cores tamanho tamanhos quantidade quantidades total subtotal jogador jogadora
jogadores atleta atletas treinador guarda redes guarda-redes capitao socio socios adepto adeptos rapaz
rapariga menino menina miudo miuda crianca criancas adulto adultos senhora homem mulher filho filha
irmao irma pai mae novo nova novos novas antigo antiga velho velha grande grandes pequeno pequena medio
media igual iguais diferente diferentes anterior anteriores proximo proxima ultimo ultima primeiro
primeira segundo segunda terceiro terceira certo certa errado errada correto correta urgente disponivel

azul azuis branco branca brancos brancas vermelho vermelha preto preta pretos pretas verde verdes amarelo
amarela laranja roxo roxa rosa cinzento cinzenta cinza castanho castanha bege dourado dourada prateado
prateada marinho claro clara escuro escura fluorescente

zero um dois duas tres quatro cinco seis sete oito nove dez onze doze treze catorze quatorze quinze
dezasseis dezassete dezoito dezanove vinte trinta quarenta cinquenta sessenta setenta oitenta noventa cem
duzia metade dobro

janeiro fevereiro marco abril maio junho julho agosto setembro outubro novembro dezembro domingo
segunda-feira terca-feira quarta-feira quinta-feira sexta-feira sabado terca quarta quinta sexta feira
semana semanas mes meses ano anos epoca natal pascoa verao inverno

duvida duvidas questao problema problemas informacao mensagem email mail telefone telemovel morada contacto
contactos instrucao instrucoes regra regras assistente sistema ficheiro tabela folha pdf csv excel foto
imagem exemplo favor atencao nota assunto referencia portanto conforme referido abaixo acima seguinte
seguintes xs xl xxl xxxl unico

viva vivam boas estimado estimados estimada estimadas prezado prezados valeu fixe otimo excelente perfeito combinado
falta faltam faltou passa passam passar deixo deixa deixem fechado fechar conseguem consegue consigo
conseguimos lamento lamentamos teremos tera terao vamos ficamos mantem mantemos manter resto reduzir
reducao aumentar aumento devido orcamentado decidimos decidiu decidiram decidi preferem prefere preferimos
prefiro levantar recolher transportadora correcao atualizacao novidades entretanto relativamente quanto
segundo caso apenas basta chega chegou chegaram saiu enganei enganamos esqueci esquecemos reparei
reparamos gostei adorei adoramos gostaram urgente atraso atrasado

hello hi hey dear thanks thank you regards best kind yes no ok okay please we our us they them it its
my your his her the an and or but not is are was were be been being have has had do does did can could
would will shall should may might must of to in on at by for from with without about into over under
this that these those there here what which who when where why how all any some each other same new old
approve approved approval accept accepted confirm confirmed proceed change changes add remove order
orders quote proposal shirt shirts jersey short shorts sock socks size sizes colour color colours colors
quantity name names number numbers print printed back front team club player players coach please send
sending attached attachment list price delivery date week month today tomorrow yesterday morning
afternoon evening monday tuesday wednesday thursday friday saturday sunday january february march april
june july august september october november december just also only still again more less than then so
if as up out one two three four five six seven eight nine ten blue white red black green yellow orange
purple pink grey gray brown navy small medium large extra need needs want wants like looking forward
hope see attached below above following thanking
""".split())

NOMES = frozenset("""
afonso agostinho albano alberto alexandra alexandre alice alicia aline amelia americo ana anabela andre
andreia angela angelo antonia antonio ariana armando arminda artur augusto aurora barbara beatriz bela
benedita benjamim bernardo bia bianca bruna bruno caetano camila carina carla carlos carlota carmo carolina
cassandra catarina cecilia celeste celia cesar cesario clara claudia claudio constanca cristiana cristiano
cristina daniel daniela dario david debora deolinda diana dinis diogo dionisio domingos duarte dulce
edgar edite eduarda eduardo elias elisa elisabete elsa ema emanuel emilia emilio enzo ester eugenia eugenio
eva fabio fabiana fatima felicidade felipe felix fernanda fernando filipa filipe flavia flavio francisca
francisco frederico gabriel gabriela gaspar gil gisela gloria goncalo graca gracinda guilherme gustavo
helder helena heloisa henrique hermano horacio hugo humberto iara igor ines iolanda irene iris isabel
isabela isac isaura isidro ivan ivo ivone jacinta jacinto jaime janete januario jessica joana joanina joao
joaquim joel jorge jose josefa josue judite julia juliana juliano julio kevin kiko lara laura lauro
leandro leonardo leonel leonor leopoldo leticia lia liliana lino lisandro livia lorena lourdes lourenco
luana lucas lucia luciana luciano lucilia ludovico luis luisa luana lurdes madalena mafalda magda manuel
manuela mara marcela marcelo marcia marcio marco marcos margarida maria mariana marilia marina mario
marisa marlene marta martim martinho mateus matias matilde mauricio mauro maximo melanie melissa micael
micaela miguel milene mirela mirian moises monica monique nadia natalia natalie nelia nelson neusa nicolau
nicole nilton noa noe noemia nuno octavio odete ofelia olga olivia orlando oscar osvaldo otilia pablo
palmira pamela patricia patricio paula paulina paulo pedro petra pietro pilar priscila quintino quiteria
rafael rafaela raquel raul rebeca regina reinaldo renata renato ricardo rita roberta roberto rodolfo
rodrigo rogerio romano romeu ronaldo rosalia rosalina rosana rosaria rui ruben rute salome salvador samuel
sancho sandra sandro santiago sara sebastiao selma sergio severino silvana silvia silvio simao simone sofia
solange sonia soraia suzana susana tadeu taina talita tamara tania tatiana telma telmo teodora teodoro
teresa tiago tito tobias tomas tome tomaz valdemar valentim valentina valeria valter vanda vanessa vasco
vera veronica vicente victor vitor viviana vivaldo wilson xavier yara yasmin ze zelia zeca zita zulmira
tita nini tete quim tozé toze xico chico nando beto guida mimi lili didi dudu juju manel tone
yuri matheus kyara enzo lorenzo ravi davi heitor benicio theo maite alana kaua ryan kelvin wesley jorginho joana joaninha
john james mary emma olivia noah liam william michael sarah jessica emily daniel peter paul george harry
jack charlie sophie lucy anna maria laura julia thomas robert richard joseph david andrew mark steven
""".split())
