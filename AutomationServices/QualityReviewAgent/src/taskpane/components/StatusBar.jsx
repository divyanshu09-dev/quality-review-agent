import React from "react";

const StatusBar = ({ status }) => {
  if (!status.message) return null;

  return (
    <div id="status" className={`status ${status.type}`}>
      {status.message}
    </div>
  );
};

export default StatusBar;
