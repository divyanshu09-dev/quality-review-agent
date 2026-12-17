import React from "react";

class ErrorBoundary extends React.Component {
  constructor(props) {
    super(props);
    this.state = { hasError: false, error: null };
  }

  static getDerivedStateFromError(error) {
    return { hasError: true, error };
  }

  componentDidCatch(error, errorInfo) {
    console.error("ErrorBoundary caught:", error, errorInfo);
  }

  render() {
    if (this.state.hasError) {
      return (
        <div style={{ padding: "20px", color: "red", fontSize: "12px" }}>
          <strong>Error:</strong> {this.state.error?.message || "An unknown error occurred"}
          <br />
          <small>Check the browser console for details.</small>
        </div>
      );
    }

    return this.props.children;
  }
}

export default ErrorBoundary;
