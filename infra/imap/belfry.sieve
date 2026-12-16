require ["fileinto", "mailbox", "variables", "envelope", "subaddress"];
# Belfry (docs/imap.md §5): a copy for a group's folder is delivered over LMTP to
# <mailbox>+<folder with "=" for "@"> by the onboarding service (inside the Docker network
# only). Nothing a sender writes (no header) ever chooses a folder.
if envelope :detail :matches "to" "*=*" {
  fileinto :create "${1}@${2}";
  stop;
}
