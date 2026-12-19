import Icon from "./Icon";

export default function ConnectionBanner() {
  return (
    <div className="ncux-banner ncux-banner-warn ncux-with-icon connection-banner">
      <Icon name="alert" size={18} />
      <span>無法連線到後端伺服器，請確認伺服器是否已啟動。</span>
    </div>
  );
}
