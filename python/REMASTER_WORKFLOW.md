# Fluxo verificável de remasterização — 10 etapas

**Base:** UGEE `e52478a1043815bb263707639a5182e4b7c32407`. Este fluxo complementa o
backend automático existente e não altera o comportamento legado da tela Evolução IA.
Utilize somente ROMs e arte próprias ou para as quais você possui autorização.
O pacote não contém a ROM nem as capturas de referência.

## Instalação e execução

Na raiz do repositório, Windows PowerShell:

```powershell
python -m pip install -e ./python
ugee-remaster --help
Copy-Item python/examples/remaster-workflow.example.json ./recipe.json
Get-FileHash ./inputs/game.rom -Algorithm SHA256
```

Linux/macOS: use `cp` e `sha256sum` ou `shasum -a 256`. Também é possível
executar `python -m ugee_ai.remaster_workflow` após instalar o pacote.

Preencha a receita. Os caminhos são relativos ao arquivo JSON, com barras `/`.
Declare a autorização apenas se realmente existir. IDs são letras ASCII minúsculas,
números e hífens (começam com uma letra). A região, versão do emulador e do core são
informadas pelo operador; não há catálogo universal confiável embutido nesta etapa.
O SHA-256 calculado tem de coincidir exatamente com o esperado.

## Etapas e evidências

| Etapa | Implementação | Evidência |
|---|---|---|
| 1 Identificação | Hash streaming, tamanho, identidade declarada, preservação dos bytes | `report.json: game` |
| 2 Análise | Categorias obrigatórias ou justificativa não aplicável; regiões e paletas registradas | `report.json: assets` |
| 3 Captura | Importar PNG real da ferramenta de captura do emulador; resolução e hash | `references/` |
| 4 Planejamento | Escala 2x/4x, resolução alvo, estilo, cores, nitidez, proporção e meta de desempenho | `visualPlan` |
| 5 Extração | Recorte explícito por coordenada, transparência opcional por cor-chave, pivô, camada e frames | `originals/` |
| 6 HD | Baseline nearest-neighbor sem inventar detalhes; atlas da arte Evolução fornecida pelo artista | `hd/`, `evolution/`, `runtime/assets/atlas.png` |
| 7 Perfis | IDs estáveis e atlas exclusiva à Evolução | `runtime/metadata/remaster.json` e renderer Rust |
| 8 Validação | Limites, alpha, hashes, retângulos, atlas, frames contínuos, tempo CPU. Relatório de execução obrigatório antes de aprovar | `report.json` |
| 9 Revisão | Comparações lado a lado e evidências dos quatro perfis; aprovar/rejeitar, sem sobrescrever a decisão | `review.json` |
| 10 Entrega | Pacote nativo UGEEHD01 com manifesto, validação pós-escrita e SHA-256 | `.ugeehd` + JSON retornado |

### Capturas e arte

1. Abra o jogo autorizado no perfil **Original** do emulador, sem shader e sem filtro.
2. Use a função de captura do emulador na resolução nativa. Registre tela inicial,
   HUD, cenários, objetos, personagens e estados de animação relevantes. Para sprites
   sobrepostos, importe uma spritesheet autorizada ou capture as camadas separadamente.
3. Defina as coordenadas `[x,y,largura,altura]` de cada recurso na receita. Se necessário,
   inclua `backgroundColor` no formato `#RRGGBB` e `backgroundTolerance` 0–255.
4. Crie a arte Evolução a partir de recursos que você pode modificar. Cada PNG deve
   ter exatamente a dimensão original multiplicada pela escala escolhida. Declare
   animações com frame começando em 0, duração em ms, pivô normalizado e camada.
5. Preencha todos os tipos de conteúdo ou justifique os não aplicáveis. As categorias
   são declaradas pelo operador; não há reconhecimento semântico automático nesta versão.

```powershell
ugee-remaster prepare recipe.json work-v1
```

A saída deve ser uma nova pasta. O relatório apresenta o SHA-256 necessário para
vincular o teste de execução. Os PNGs em `comparisons/` mostram original ampliado
à esquerda e candidato Evolução à direita — são comparações de **assets**, não
capturas de execução do renderer.

## Perfis independentes e renderer

| Perfil | Recursos | Efeitos |
|---|---|---|
| Original | frame original | nearest, integer scaling |
| Aprimorado HD | frame original, super-resolução conforme suporte | preset HD; nenhuma substituição |
| CRT Clássico | frame original | preset CRT |
| Evolução | atlas aprovada | composição com o adaptador do jogo |

O contrato `VisualProfile::remaster_atlas()` devolve o logical ID da atlas apenas
para Evolução. `GpuSpriteAtlas::for_profile()` recebe um callback para resolver
o manifesto e decodificar a textura em RGBA8. O callback deve resolver os dois
recursos do **mesmo pacote**, validar integridade, conferir `game.romSha256` em
`metadata/remaster.json` com a ROM em execução, e devolver
`SpriteAtlasManifest` / `FrameImage`. Use `GpuSpriteRenderer::render_sprites`
com posição e camada vindas do adaptador, e os índices/durações declarados para
animações. O renderer por si só não sabe onde um sprite aparece na tela.

Os perfis atuais e o proxy Stella continuam existentes. Para plataformas sem
adaptador, a integração ao gameplay é pendente; uma atlas não transforma
automaticamente frames de qualquer emulador em uma cena de sprites.

## Teste e aprovação

Crie um relatório de execução JSON a partir de medições reais de cada perfil
(em hardware e versão do emulador/core declarados). Campos obrigatórios:

- `romSha256`, `reportSha256` (hash de `work-v1/report.json`), `hardware`, `emulator`, `core`.
- `profiles`: mapa com as chaves `original`, `aprimorado_hd`, `crt_classic`, `evolution`.
- Cada perfil contém `fps` (número medido), `frames` (número observado),
  `shaderValid`, `controlsPassed`, `visualPassed`, `animationPassed` e
  `replacementsActive` (booleanos). Somente Evolução pode ter substituições ativas.
- Valide o shader com o pipeline real (por exemplo, testes Naga do crate renderer
  para WGSL) e registre as condições de execução em `--notes`.

A ferramenta compara FPS e tamanho de amostra com as metas da receita e bloqueia
a aprovação se alguma verificação for negativa, uma evidência faltar ou o teste
for de outra ROM/trabalho. Os indicadores são atestados pelo operador; não são
telemetria assinada nem uma captura automatizada pela ferramenta.

Após conferir todas as evidências:

```powershell
ugee-remaster review work-v1 --reviewer "Nome" --decision approved --runtime-report runtime-test.json --check captures_authentic --check visual_fidelity --check animation --check controls --check renderer --check shaders --check performance --notes "Descrever hardware, resultados, checagem visual e controles"
ugee-remaster package work-v1 my-game-evolution.ugeehd
ugee-remaster validate my-game-evolution.ugeehd --rom ./inputs/game.rom
```

Se reprovar:

```powershell
ugee-remaster review work-v1 --reviewer "Nome" --decision rejected --notes "Motivo"
```

Corrija a receita e crie `work-v2`. O pacote não pode ser sobrescrito nem criado
dentro da pasta de trabalho. A revisão está vinculada aos hashes do trabalho,
mas não é uma assinatura digital. Para validar também no núcleo Rust:

```powershell
cargo run -p ugee-packages --bin ugee-hd -- validate my-game-evolution.ugeehd
```

## Testes e limites

```powershell
$env:PYTHONPATH = "python"
python -m unittest teste.python.test_remaster_workflow teste.python.test_sprite_pipeline teste.python.test_remaster -v
cargo test -p ugee-renderer --test visual_profiles
cargo test -p ugee-renderer --test sprite_shader
```

A CI inclui uma validação de interoperabilidade com o executável Rust `ugee-hd`.
Os novos testes Python usam apenas arquivos e sprites geométricos sintéticos; não
representam uma ROM jogável, shader executado ou aprovação artística real.

Não está incluído um extrator universal de ROM, integração completa a todos os
cores, geração de arte protegida, teste de controle físico, captura automatizada
de RetroArch ou instalação automática pela UI da receita v1. Para estas etapas,
cada plataforma precisa de um adaptador e arte autorizada. O fluxo geral impede
que uma etapa pendente seja considerada uma entrega aprovada.

## Interface Desktop e captura RetroArch / Stella

Na ficha do jogo Atari 2600, selecione o emulador Libretro e o núcleo Stella
(ou Stella2014) e abra **Remasterização em 10 etapas** na área de execução.
Encerre as sessões de jogo abertas. Escolha uma receita autorizada com SHA-256 da ROM correta. Informe de um a seis
números de frames (1–3600), confirme a autorização e clique em Capturar.
O backend usa o executável e o core do plano de execução do jogo selecionado,
iniciando RetroArch com `--max-frames`, `--max-frames-ss` e
`--max-frames-ss-path`. É necessário um build do RetroArch com suporte a essas
opções de captura. O emulador é executado novamente a partir da inicialização
para cada frame, com uma cópia da ROM e configuração, logs e diretórios de
salvamento descartáveis. Não usa comandos por rede, captura de desktop, nem
altera a sessão normal do jogo. Cada execução tem timeout de 90 segundos.

A captura cria uma pasta ao lado da receita e um novo JSON contendo os IDs,
caminhos relativos, dimensões e hashes das imagens PNG. A receita e a ROM
originais são preservadas. Confira as capturas, ajuste os retângulos e os IDs
dos assets na nova receita e complete os demais campos antes de preparar.
O número solicitado é um limite de execução do RetroArch, não um timestamp
assinável nem garantia de que a tela inicial contém todos os elementos.
A resolução registrada é a do PNG recebido; confira proporções e resolução
nativa antes da aprovação. Outros emuladores e cores são rejeitados explicitamente.

O painel permite preparar, reabrir um trabalho, visualizar comparações de
assets, registrar rejeição/aprovação com os sete controles e o relatório
de execução real, empacotar e validar. A aprovação não é automática; a
exportação não instala nem ativa os sprites em tempo real. Selecionar
Aprimorado HD ou Evolução não executa mais geração remota automaticamente.
As funções legadas do backend permanecem disponíveis para compatibilidade,
mas não são utilizadas pelo novo painel. A captura real precisa ser
validada com uma instalação RetroArch/Stella compatível e ROM autorizada.

Testes isolados: `python -m unittest teste.python.test_desktop_workflow -v`.
As fixtures de captura simulam o processo do RetroArch, não executam ROMs
ou validam screenshots de um core real.

## Runtime de substituição de regiões ao vivo

Novas preparações gravam `liveMatch` no catálogo: SHA-256 dos bytes RGBA8
nativos antes da remoção de fundo, resolução integral do frame e, quando
aplicável, a cor de fundo plana declarada explicitamente pelo operador.
A captura precisa corresponder aos pixels nativos do backend, sem filtros,
escalonamento, rotação ou bordas adicionadas. Assets transparentes sobre uma
captura opaca sem fundo plano exato são deixados sem regra de runtime.
Pacotes antigos continuam legíveis, mas não possuem regras ao vivo; uma
nova preparação/revisão é necessária para obtê-las.

O backend nativo calcula SHA-256 da ROM efetivamente carregada e chama
`ugee_core::hd_packages::load_active_live_sprites` com o jogo, a plataforma e
o perfil. O carregador verifica a resolução dos arquivos pelo PackageManager
e rejeita misturas de versões, atlas inválidas e ROM incompatível. O backend
entrega frames RGBA8 compactados ao `LiveSpriteRuntime::process` ou a
`SurfacePresenter::render_live_frame_with_profile`. Para renderização
offscreen utilize `GpuCompositor::render_live_frame_to_target_with_profile`.
Só Evolução aplica substituições. Um frame incompatível ou com regiões
sobrepostas ambíguas mantém pixels originais nessas áreas; a contagem
`applied` permite monitorar cobertura. O conteúdo original não é alterado.

Esta é uma implementação conservadora por recorte exato e posição fixa,
não um detector semântico, rastreador de objetos ou integração automática
com o callback de vídeo de todos os cores Libretro. Movimentos precisam
de referências nas posições correspondentes; fundos variáveis, alterações
de paleta e oclusões podem resultar em fallback. O backend precisa conectar
a chegada de frames ao runtime; o processo externo RetroArch do Desktop
ainda não chama essa API. A composição CPU tem limite de 16 milhões de
pixels HD por frame e usa a GPU para apresentação; desempenho de 60 FPS
depende de hardware e de conteúdo, e deve ser medido em jogo. A revisão
manual e a evidência real continuam obrigatórias antes de empacotar.

Testes: `cargo test -p ugee-renderer --test live_sprite`, e, com adaptador
wgpu disponível, `cargo test -p ugee-renderer --test live_sprite -- --ignored`.
A CI de interoperabilidade também instala, ativa e testa um pacote sintético
Python com `live_package_smoke`, sem ROM comercial nem arte protegida.
