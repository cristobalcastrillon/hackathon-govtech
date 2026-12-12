# Herramientas de la VM compartida

Copia versionada de lo instalado en `~/.team/` de la VM (ver AGENTS.md §3).
El registro `equipo.tsv` (llaves ↔ personas) **no** se versiona.

Instalación en una VM nueva:

```bash
mkdir -p ~/.team && cp -r tools/vm/{bin,hooks,identidad.sh} ~/.team/
printf '# huella_llave_ssh\tusuario\tnombre_completo\temail\n' > ~/.team/equipo.tsv
printf '# rama\tusuario\n' > ~/.team/ramas.tsv
sed -i '1a [ -f "$HOME/.team/identidad.sh" ] \&\& . "$HOME/.team/identidad.sh"' ~/.bashrc
git -C ~/hackathon-govtech config core.hooksPath ~/.team/hooks
echo 'ExposeAuthInfo yes' | sudo tee /etc/ssh/sshd_config.d/60-expose-auth-info.conf && sudo systemctl reload ssh
```
