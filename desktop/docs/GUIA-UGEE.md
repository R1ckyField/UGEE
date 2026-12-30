# Navegação UGEE e Bloco 9 AGE

- Escolha a plataforma usando direcional ou setas. A contagem usa os arquivos ROM reconhecidos pelo catálogo (não o número de páginas ou o filtro de jogos). A prévia busca um vídeo aleatório da lista verificada inteira; se não houver um vídeo válido entre até oito tentativas, usa uma imagem disponível ou o indicador sem mídia. A prévia não muda o jogo que será executado.
- A (verde) entra na plataforma; na biblioteca, A inicia o jogo selecionado pelo emulador e núcleo configurados (primeiro da configuração quando não há seleção explícita). B (vermelho) volta/cancela, Y (amarelo) abre o menu e X (azul) abre opções do jogo: emulador, núcleo, perfil gráfico e fluxo de remasterização. A busca continua no menu Y > Procurar jogo. Teclado: A/Enter, B/Esc, X e Y.
- O aplicativo não cria ROMs nem vídeos. Use sua biblioteca local autorizada e gamelist.xml com referências de mídia válidas.
- A mensagem MSVC "Criando biblioteca ...dll.lib e objeto ...dll.exp" é informação do linker exibida como warning; não é uma falha quando Rust informa Finished. Não desabilitamos todos os avisos do compilador.
- AUGEE.bat inicia o Vite via API programática, com porta 1420 exclusiva. Se o servidor desta mesma pasta já estiver ativo com o identificador UGEE, reutiliza-o; se a porta estiver ocupada por outro processo ou Vite antigo, mostra instruções de encerramento manual sem matar nenhum processo nem ignorar bloqueios. Feche o terminal anterior com Ctrl+C antes da primeira execução da atualização.

## AGE (Bloco 9): situação de execução

Nos perfis do Atari 2600, X > perfil gráfico > Aprimorado HD/CRT/Evolução permite escolher o perfil já suportado pelo launcher. Entretanto, escolher Evolution **não ativa automaticamente o AGE** em uma sessão de RetroArch/Stella externo. O compositor precisa consumir frames reais por meio de AgeSession; a ponte já está disponível em Rust e Python, mas o callback do emulador não foi integrado nesta alteração.

Teste verificável do Bloco 9 com frame sintético (da raiz do projeto):

```
python -m pip install -e ./python
cargo run --locked -p ugee-ai --example age_smoke
```

Veja python/AGE.md. Para uso em jogo real, a etapa pendente é integrar o callback de vídeo do core autorizado, obter o SHA-256 real da ROM, alimentar AgeSession com FrameImage e apresentar resultado correspondente à sequência sem atrasar áudio ou controles. Não indique que um jogo está remasterizado por AGE só por selecionar Evolution.
