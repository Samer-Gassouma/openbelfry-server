require ["fileinto", "mailbox", "variables"];
# Belfry (docs/imap.md §5): a copy for a group's folder carries the folder's name in this
# header, which the belfry writes itself (any such header from outside is removed first).
if header :matches "X-Belfry-Folder" "*" {
  fileinto :create "${1}";
  stop;
}
