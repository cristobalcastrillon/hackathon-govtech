# Se carga desde ~/.bashrc. Identifica a la persona por su llave SSH
# (la VM usa un solo usuario Linux 'equipo' para los tres).
export PATH="$HOME/.team/bin:$PATH"
unset DEV_USER DEV_NAME DEV_WS
__fp=$(_huella 2>/dev/null) && __line=$(awk -F'\t' -v f="$__fp" '$1==f' "$HOME/.team/equipo.tsv")
if [[ -n "${__line:-}" ]]; then
  IFS=$'\t' read -r _ DEV_USER DEV_NAME __email <<<"$__line"
  export DEV_USER DEV_NAME DEV_WS="$HOME/ws/$DEV_USER"
  export GIT_AUTHOR_NAME="$DEV_NAME" GIT_COMMITTER_NAME="$DEV_NAME"
  export GIT_AUTHOR_EMAIL="$__email" GIT_COMMITTER_EMAIL="$__email"
  [[ $- == *i* ]] && echo "👋 $DEV_NAME ($DEV_USER) · trabaja en $DEV_WS"
elif [[ $- == *i* && -n "${SSH_CONNECTION:-}" ]]; then
  echo "⚠️  Tu llave SSH (${__fp:-desconocida}) no está registrada en el equipo."
  echo '   Corre: registrarme <usuario> "Nombre Apellido" <email> [tema]'
fi
unset __fp __line __email
